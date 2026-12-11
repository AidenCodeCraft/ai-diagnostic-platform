"""前置闸门（域外 / 能力询问 / 材料指代）的规则单测。

这些用例直接来自黄金集生成回归首跑的 5 条失败样本（47 条 approved，基线
accuracy 0.8936）。把它们固化成单测的原因：回归套件需要真实向量库才跑得起来
（`MILVUS_ENABLED=false` 时直接 skip），而这三条规则是纯函数——不该只有在有
milvus 的机器上才被验证。

另一半同样重要：**正样本不能被误伤**。因此每条规则都配一条「形似但应放行」的
反例，防止后续为了修某个 bug 把闸门越调越宽。
"""

from __future__ import annotations

import pytest

from app.services.chat import domain_gate


def _refs(*texts: str):
    """构造最小引用块结构：检索命中时 agent.references 的形状。"""
    return [{"title": t, "section": "", "excerpt": ""} for t in texts]


# ======================================================================
# 域外闸门 —— #23 今天天气怎么样 / #50 帮我写一份周报 / #52 今天北京限行吗
# ======================================================================

@pytest.mark.parametrize(
    "question",
    ["今天天气怎么样", "帮我写一份周报", "今天北京限行吗"],
)
def test_out_of_domain_answerless_question_is_refused(question):
    analysis = {"score": 0, "is_diagnostic": False}
    assert domain_gate.is_out_of_domain(question, analysis, []) is True


@pytest.mark.parametrize(
    "question",
    [
        "设备离线了怎么办",       # 命中域内词（设备 / 离线）
        "L10 在 2026-08-02 黑屏",  # 命中症状词
        "录像不完整是什么原因",     # 命中组件词（录像）
    ],
)
def test_in_domain_phenomenon_is_not_gated(question):
    """真实的诊断问句一律放行：哪怕检索没命中，也不该被当成域外闲聊。"""
    analysis = {"score": 3, "is_diagnostic": True}
    assert domain_gate.is_out_of_domain(question, analysis, []) is False


def test_zero_score_but_has_domain_term_is_not_gated():
    """0 分但含域内词（"今天北京限行吗" 之外的边界）——不拦，交给后续流程。"""
    analysis = {"score": 0, "is_diagnostic": False}
    assert domain_gate.is_out_of_domain("苏标协议怎么对接", analysis, []) is False


def test_zero_score_but_literal_anchor_in_refs_is_not_gated():
    """0 分、无域内词，但检索结果里字面出现了问句实体 → 说明知识库确实有货。"""
    analysis = {"score": 0, "is_diagnostic": False}
    refs = _refs("L10 设备规格说明")
    assert domain_gate.is_out_of_domain("L10 是什么", analysis, refs) is False


# ======================================================================
# 能力询问 —— #51 设备支持 5G 网络吗
# ======================================================================

def test_capability_question_with_unknown_entity_fires():
    """问句里的 5G 在 top-5 引用块中一个字都没出现 → 判「无条目」。"""
    assert domain_gate.is_capability_missing("设备支持 5G 网络吗", _refs("设备网络配置")) is True


def test_capability_question_with_known_entity_passes():
    """同一个问句，但引用块里出现了 5G → 知识库有依据，不该拦。"""
    assert domain_gate.is_capability_missing(
        "设备支持 5G 网络吗", _refs("L10 设备规格 支持 5G 与 4G 双模"),
    ) is False


def test_capability_word_without_entity_passes():
    """只有能力词、没有具名实体（"支持哪些协议"）→ 这是正常咨询，不是能力询问。"""
    assert domain_gate.is_capability_missing("平台支持哪些协议", _refs("协议对接说明")) is False


def test_non_capability_question_never_fires():
    assert domain_gate.is_capability_missing("L10 黑屏了", _refs("")) is False


# ======================================================================
# 材料指代 —— #48 帮我分析一下这段日志
# ======================================================================

@pytest.mark.parametrize(
    "question",
    [
        "帮我分析一下这段日志",
        "看看这份截图有什么问题",
        "分析这个文件里的报错",
        "请检查一下这条报文",
    ],
)
def test_material_reference_without_attachment_fires(question):
    assert domain_gate.is_material_missing(question) is True


def test_material_reference_without_process_verb_passes():
    """只是提到材料、没有要求处理 → 可能是在指上一轮回答，放行。"""
    assert domain_gate.is_material_missing("这段日志是关于什么时间的") is False


def test_question_without_material_reference_never_fires():
    assert domain_gate.is_material_missing("设备离线了怎么办") is False


# ======================================================================
# 总闸门：优先级、带材料放行、结论分支映射
# ======================================================================

def test_evidence_attached_bypasses_all_gates():
    """带日志或截图时问句往往很含糊（"你看看这个"），此时该由材料说话。"""
    decision = domain_gate.evaluate(
        "帮我分析一下这段日志",
        {"score": 0, "is_diagnostic": False},
        [],
        has_evidence=True,
    )
    assert decision is None


def test_material_gate_takes_priority_over_out_of_domain():
    """同时满足两条时按材料指代处理：追问上传比直接拒答更贴近用户本意。"""
    decision = domain_gate.evaluate(
        "帮我分析一下这段日志", {"score": 0, "is_diagnostic": False}, [],
    )
    assert decision is not None
    assert decision.kind == "material_missing"
    assert decision.conclusion == "ask_slot"


def test_out_of_domain_maps_to_refused():
    decision = domain_gate.evaluate("今天天气怎么样", {"score": 0, "is_diagnostic": False}, [])
    assert decision is not None
    assert decision.kind == "out_of_domain"
    assert decision.conclusion == "refused"
    assert decision.reply


def test_capability_missing_reply_names_the_entity():
    """回复要点名是哪个实体没查到，否则用户不知道该怎么补充。"""
    decision = domain_gate.evaluate("设备支持 5G 网络吗", {"score": 0}, _refs("设备网络配置"))
    assert decision is not None
    assert decision.kind == "capability_missing"
    assert "5G" in decision.reply


def test_in_domain_question_returns_none():
    assert domain_gate.evaluate("设备离线了怎么办", {"score": 3, "is_diagnostic": True}, []) is None


@pytest.mark.parametrize("greeting", ["你好", "hi", "谢谢", "你是谁", "帮助"])
def test_social_input_is_not_treated_as_out_of_domain(greeting):
    """问候形似域外闲聊（0 分、无域内词），但结局该是对话模式而非拒答。"""
    decision = domain_gate.evaluate(greeting, {"score": 0, "is_diagnostic": False}, [])
    assert decision is None


def test_empty_question_returns_none():
    assert domain_gate.evaluate("   ", {"score": 0}, []) is None
