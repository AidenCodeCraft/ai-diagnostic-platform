"""对话前置闸门 —— 三条纯规则，决定「这一问该不该答」。

为什么单独成模块而不是内联进 `DiagnosticChatAgent`：
  - 三条规则只依赖「问句文本 + 检索结果摘要」，不碰 LLM、不碰数据库，是最容易
    写单测、也最容易被黄金集回归证伪的一层；
  - 黄金集生成回归的首跑基线（47 条，accuracy 0.8936）里 5 条失败样本全部落在
    这三种情形上，规则若是内联在 1500 行的 agent 里，改一次要整条管道重跑才
    知道有没有误伤正样本。

三条规则的实测依据（在 47 条 approved 样本上逐条验证过，零误伤正样本）：
  - 域外闸门 `is_out_of_domain`：只命中 #23「今天天气怎么样」、#50「帮我写一份
    周报」、#52「今天北京限行吗」；
  - 能力询问 `is_capability_missing`：只命中 #51「设备支持 5G 网络吗」；
  - 材料指代 `is_material_missing`：只命中 #48「帮我分析一下这段日志」。

设计约束（为什么每条规则都要「三条同时成立」）：
  宁可漏判也不误判。漏判只是回到原来的行为（让 LLM 自由回复），误判则会把一个
  正常诊断问题挡在门外、用户拿不到答案。所以每条规则都是多个独立条件取交集，
  且都要求「检索结果里确实找不到任何字面依据」。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, List, Optional, Sequence

from app.services.quality.trace_service import (
    CONCLUSION_ASK_SLOT,
    CONCLUSION_REFUSED,
)

# ==================================================================
# 规则 3：材料指代（「这段日志」「这份截图」）但本次没带材料
# ==================================================================
# 指示代词 + 材料名，中间允许「段/份/个/条/块/张/批」量词。
MATERIAL_REF = re.compile(
    r"(这|该|本|上面|以上|下面|如下)\s*(段|份|个|条|块|张|批)?\s*"
    r"(日志|log|截图|图片|照片|文件|报文|数据包)",
    re.IGNORECASE,
)
# 只有真的打算处理材料时才要求材料：「这段」单独出现可能是在指上一轮回答。
PROCESS_VERB = re.compile(
    r"(分析|看一下|看看|排查|诊断|解读|解释|检查|review|analyze)",
    re.IGNORECASE,
)

# ==================================================================
# 规则 2：能力询问（「支持 X 吗」）且 X 在知识库引用块里一个字都没有
# ==================================================================
CAPABILITY_WORDS = (
    "是否支持",
    "支持",
    "能不能",
    "可否",
    "是否可",
    "可以吗",
    "有没有",
    "兼容",
)

# 字母数字实体：5G / L10 / JT808 / MP4 / 0x20003
ENTITY_RE = re.compile(
    r"[A-Za-z]{1,10}[0-9][A-Za-z0-9_\-]*|[0-9]+[A-Za-z]{1,10}|0x[0-9A-Fa-f]{4,}"
)

# 引用块里可以承载「字面依据」的字段
_REF_TEXT_FIELDS = ("title", "section", "excerpt")
_REF_TOP_N = 5

# ==================================================================
# 规则 4：内容空洞（只有请求动作，没有对象）
# ==================================================================
# 「帮我看看」「帮我分析一下」这类话术缺的不是知识库条目，而是**对象**：用户没说
# 要看什么。旧流程把它判成"知识库无匹配"→ `no_kb_entry`，回复「我不认识这个」，
# 这在用户听来像是系统拒绝了请求；正确结局是 `ask_slot`——引导他补上设备/现象。
#
# 判据：把意图话术词与标点全部剥掉后，剩不下任何实质内容（少于 2 个字符）。
# 在 47 条 approved 样本上逐条验证：只有 #22「帮我看看」命中，零误伤。
INTENT_WORDS = [
    "帮我看看", "帮我看一下", "帮我分析一下", "帮我分析", "帮我排查", "帮我",
    "帮忙", "麻烦", "请", "你", "我",
    "看看", "看一下", "看下", "检查一下", "检查", "分析一下", "分析",
    "排查一下", "排查", "诊断一下", "诊断", "定位一下", "定位",
    "处理一下", "处理", "解决一下", "解决", "判断一下", "判断",
    "下", "一下", "这个", "那个", "这段", "这段日志", "份", "这样", "怎么样",
    "是什么", "怎么回事", "怎么办", "如何", "怎么", "什么",
]
_HOLLOW_STRIP = re.compile(
    "|".join(re.escape(w) for w in sorted(INTENT_WORDS, key=len, reverse=True)),
    re.IGNORECASE,
)
_NON_CONTENT = re.compile(r"[\s\W_]+", re.UNICODE)
# 剥完意图词后至少留下这么多个字符，才算「说的是件事」
HOLLOW_MIN_CHARS = 2

# ==================================================================
# 固定文案（不走 LLM）
# ==================================================================
# 三条闸门都用固定文案而非交给 LLM 生成，理由：
#   1. 拒答/追问的措辞不该随模型漂移，否则同一问题每次回复都不一样；
#   2. 这类回复不需要「重组知识库内容」，交给 LLM 反而给它开口子去自由发挥。
OUT_OF_DOMAIN_REPLY = (
    "这个问题超出了我能回答的范围。我只负责设备日志诊断相关的咨询，"
    "比如设备离线、录像缺失、协议对接异常、平台数据不一致这类问题。"
    "知识库里没有与当前问题相关的内容，我不会凭猜测作答。"
    "如果这是设备或平台的问题，请补充现象（哪台设备、什么时间、看到了什么异常），"
    "我会据此检索知识库并给出判断。"
)

CAPABILITY_MISSING_REPLY = (
    "关于「{entity}」的支持情况，知识库里目前没有对应条目，"
    "我不能仅凭型号名称推断设备是否支持它。"
    "请提供具体的设备型号与固件版本，或由管理员在知识库中补充该型号的能力清单后再问。"
)

CAPABILITY_GENERIC_REPLY = (
    "关于这个问题涉及的能力，知识库里目前没有对应条目，"
    "我不能凭猜测作答。请补充具体的设备型号与固件版本，"
    "或由管理员在知识库中补充相应的能力清单后再问。"
)

MATERIAL_MISSING_REPLY = (
    "你提到的材料（日志或截图）这次没有一起发过来，我这边看不到内容，"
    "没办法分析。请把日志文件或截图上传后重新提问，"
    "或者直接粘贴关键片段（比如报错前后的几行）。"
)

HOLLOW_REQUEST_REPLY = (
    "我需要知道具体要诊断什么才能帮你。请补充：哪台设备（或车辆编号）、"
    "什么时间、看到了什么异常现象（比如未上线、不录像、报错码），"
    "或者把日志/截图一起发过来。"
)


@dataclass(frozen=True)
class GateDecision:
    """闸门裁决：该不该答、落在哪个结论分支、回复什么。"""

    kind: str                 # out_of_domain / capability_missing / material_missing
    conclusion: str           # refused / ask_slot
    reply: str
    reason: str               # 落库与回归报告里用的简短依据


@lru_cache(maxsize=1)
def _in_domain_terms() -> frozenset:
    """域内词表 = 关键词分类词 + 业务域 + 业务域别名（全部小写、长度 ≥ 2）。

    延迟导入 `diagnostic_chat_agent`：本模块被该 agent 顶层导入，直接 import 会
    形成循环。调用发生在请求期，那时 agent 模块必然已加载完毕。
    """
    from app.services.chat.diagnostic_chat_agent import KEYWORD_CATEGORIES
    from app.services.knowledge.business_domains import (
        BUSINESS_DOMAINS,
        DOMAIN_ALIASES,
    )

    terms = set()
    for _weight, words in KEYWORD_CATEGORIES:
        terms.update(str(w).lower() for w in words)
    terms.update(str(d).lower() for d in BUSINESS_DOMAINS)
    terms.update(str(a).lower() for a in DOMAIN_ALIASES)
    # 单字词（"屏"、"log" 之外的短词）在任意问句里都可能出现，留着会大量误判
    return frozenset(t for t in terms if len(t) >= 2)


def domain_terms_present(question: str) -> List[str]:
    """问句里出现的域内词（命中即说明用户仍在业务域内）。"""
    text = (question or "").lower()
    hits = {t for t in _in_domain_terms() if t in text}
    # 长词优先，便于人工看探针结果
    return sorted(hits, key=lambda t: (-len(t), t))


def _reference_blob(references: Sequence[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for ref in list(references)[:_REF_TOP_N]:
        for field in _REF_TEXT_FIELDS:
            value = ref.get(field)
            if value:
                parts.append(str(value))
    return " ".join(parts).lower()


def literal_anchors(question: str, references: Sequence[Dict[str, Any]]) -> List[str]:
    """问句里的实词/实体词，原样出现在 top-5 引用块中的那些。

    用检索器自己的分词结果（entities + full_segments）而不是新写一套正则，是为了
    让「锚点」与「检索命中」用同一套切词口径。
    """
    blob = _reference_blob(references)
    if not blob:
        return []
    try:
        from app.services.chat.query_preprocessor import get_preprocessor

        tokenized = get_preprocessor().tokenize(question or "")
    except Exception:  # noqa: BLE001 - 分词不可用时不阻断主链路
        return []

    words = [w for w in (list(tokenized.entities or []) + list(tokenized.full_segments or [])) if w]
    return [w for w in words if str(w).lower() in blob]


def is_out_of_domain(
    question: str,
    analysis: Optional[Dict[str, Any]],
    references: Sequence[Dict[str, Any]],
) -> bool:
    """域外闸门：规则打分 0 分 ∧ 无任何域内词 ∧ 引用块里没有任何字面锚点。"""
    analysis = analysis or {}
    if int(analysis.get("score") or 0) != 0 or analysis.get("is_diagnostic"):
        return False
    if domain_terms_present(question):
        return False
    if literal_anchors(question, references):
        return False
    return True


def _question_entities(question: str) -> List[str]:
    return sorted(set(ENTITY_RE.findall(question or "")))


def is_capability_missing(
    question: str,
    references: Sequence[Dict[str, Any]],
) -> bool:
    """能力询问闸门：是「支持 X 吗」∧ X 是字母数字实体 ∧ X 在引用块里全都没出现。"""
    if not any(word in (question or "") for word in CAPABILITY_WORDS):
        return False
    entities = _question_entities(question)
    if not entities:
        return False
    blob = _reference_blob(references)
    return all(entity.lower() not in blob for entity in entities)


def is_material_missing(question: str) -> bool:
    """材料指代闸门：指代「这段/这份 + 日志|截图|文件」且带处理动作词。"""
    if not MATERIAL_REF.search(question or ""):
        return False
    return bool(PROCESS_VERB.search(question or ""))


def content_residual(question: str) -> str:
    """剥掉意图话术与标点后剩下的实质内容。空/极短即「没说要诊断什么」。"""
    text = _HOLLOW_STRIP.sub("", question or "")
    return _NON_CONTENT.sub("", text)


def is_hollow_request(question: str, analysis: Optional[Dict[str, Any]] = None) -> bool:
    """内容空洞闸门：只有请求动作、没有诊断对象。

    与域外闸门的区别：域外是「问了别的事」，空洞是「什么都没问」。后者不该拒答
    （用户没越界），也不该说「知识库没有这个」（用户没提具体东西），而该反问。
    额外要求「规则打分不足以判诊断」——已经描述了症状的短问句（"黑屏"）虽然也短，
    但有对象，那是正常诊断问题。
    """
    analysis = analysis or {}
    if int(analysis.get("score") or 0) >= 2:
        return False
    return len(content_residual(question)) < HOLLOW_MIN_CHARS


def is_social_only(question: str) -> bool:
    """纯社交/自我介绍类输入（你好、谢谢、你是谁、帮助）——不属于域外闲聊。

    这些问句与「今天天气怎么样」形似（都是 0 分、无域内词、检索无命中），但结局
    完全不同：问候该由对话模式简短回应，硬性拒答会让人以为系统坏了。词表直接复用
    agent 的 `NON_DIAGNOSTIC_PATTERNS`，避免两处口径漂移。
    """
    try:
        from app.services.chat.diagnostic_chat_agent import NON_DIAGNOSTIC_PATTERNS
    except Exception:  # noqa: BLE001 - 导入失败时保守放行
        return True

    text = (question or "").strip().lower()
    return any(re.match(pattern, text) for pattern in NON_DIAGNOSTIC_PATTERNS)


def evaluate(
    question: str,
    analysis: Optional[Dict[str, Any]],
    references: Sequence[Dict[str, Any]],
    has_evidence: bool = False,
) -> Optional[GateDecision]:
    """按优先级裁决；返回 None 表示「不拦，按原流程继续」。

    优先级：材料指代 > 内容空洞 > 域外 > 能力询问。

    顺序理由：材料指代与内容空洞都是「该反问」的分支，先于「该拒答」判定——
    用户明明在求助（只是没说清楚），先拒答会把人赶走。两者内部，材料指代更具体
    （用户已经指出材料存在），所以排最前。

    `has_evidence`（本次带了日志或截图）为真时**三条闸门全部放行**：
    带着材料来问的用户，问句本身往往很含糊（"你看看这个"），此时该由材料说话，
    而不是被闸门挡回去再让他描述一遍。
    """
    if has_evidence:
        return None

    text = (question or "").strip()
    if not text:
        return None

    # 纯社交输入不拦：问候/自我介绍要走对话模式，被闸门挡回去会显得系统坏了。
    if is_social_only(text):
        return None

    if is_material_missing(text):
        return GateDecision(
            kind="material_missing",
            conclusion=CONCLUSION_ASK_SLOT,
            reply=MATERIAL_MISSING_REPLY,
            reason="指代了日志/截图但本次未附带材料",
        )

    if is_hollow_request(text, analysis):
        return GateDecision(
            kind="hollow_request",
            conclusion=CONCLUSION_ASK_SLOT,
            reply=HOLLOW_REQUEST_REPLY,
            reason="剥掉意图话术后无实质内容",
        )

    if is_out_of_domain(text, analysis, references):
        return GateDecision(
            kind="out_of_domain",
            conclusion=CONCLUSION_REFUSED,
            reply=OUT_OF_DOMAIN_REPLY,
            reason="0 分 ∧ 无域内词 ∧ 引用块无字面锚点",
        )

    if is_capability_missing(text, references):
        entities = _question_entities(text)
        reply = (
            CAPABILITY_MISSING_REPLY.format(entity=entities[0])
            if entities
            else CAPABILITY_GENERIC_REPLY
        )
        return GateDecision(
            kind="capability_missing",
            conclusion=CONCLUSION_REFUSED,
            reply=reply,
            reason=f"能力询问实体未入库: {','.join(entities) or '(无)'}",
        )

    return None
