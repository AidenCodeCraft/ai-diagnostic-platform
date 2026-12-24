"""用户工作区服务：个人收藏、诊断任务、结论卡、快捷动作与证据抽屉。

本模块不调用 LLM，也不访问文件系统：结论与草稿均从回答正文做确定性的本地提取。
所有写操作仅在各自的 commit 中落库；异常统一回滚。快捷动作只返回待确认的草稿，
不会修改消息、不会写结论缓存、不会发送消息或写入知识库/工单。
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.chat.chat_image import ChatImageUpload
from app.models.chat.chat_session import ChatMessage
from app.models.chat.user_workspace import (
    DiagnosticTask,
    MessageInsight,
    UserFavorite,
)
from app.models.diagnostics.analysis import Analysis
from app.models.diagnostics.log import Log
from app.models.knowledge.knowledge import KnowledgeDocument, KnowledgeSection
from app.services.chat.chat_service import ChatService


FAVORITE_TITLE_MAX = 200
FAVORITE_DEVICE_MAX = 100
FAVORITE_FAULT_MAX = 100
TASK_TITLE_MAX = 200
TASK_KIND_MAX = 32
TASK_STAGE_MAX = 100
TASK_STATUSES = ("queued", "running", "completed", "failed", "cancelled")
TASK_PATCH_STATUSES = ("running", "completed", "failed", "cancelled")
TASK_TERMINAL_STATUSES = ("completed", "failed", "cancelled")

ACTION_TYPES = (
    "checklist",
    "followup",
    "customer_reply",
    "knowledge_draft",
    "ticket_draft",
)
ACTION_TITLES = {
    "checklist": "排查清单",
    "followup": "继续追问",
    "customer_reply": "客户回复",
    "knowledge_draft": "知识库草稿",
    # action key 保留兼容；用户可见文案如实描述为诊断摘要（未接入工单系统）。
    "ticket_draft": "复制诊断摘要",
}

# 结论卡是“回答完整度 / 可执行性”的本地规则评估，不是模型给出的可信概率。
COMPLETENESS_LEVELS = ("high", "medium", "low")
_COMPLETENESS_LABELS = {"high": "完整", "medium": "部分", "low": "不足"}
_COMPLETENESS_FALLBACK_BASIS = {
    "high": "已给出具体原因与可执行步骤",
    "medium": "仅给出具体原因或可执行步骤之一，回答不够完整",
    "low": "缺少具体原因与可执行步骤",
}
EXTRACTION_MODE = "deterministic_rule"
EXTRACTION_NOTICE = "仅按本地规则重新提取要点，不调用模型"


# ---------------------------------------------------------------------------
# 异常（路由层转换为 HTTPException，服务层不依赖 FastAPI）
# ---------------------------------------------------------------------------


class WorkspaceError(Exception):
    status_code = 400

    def __init__(self, detail: str, status_code: Optional[int] = None):
        super().__init__(detail)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code


class WorkspaceNotFound(WorkspaceError):
    status_code = 404


class WorkspaceBadRequest(WorkspaceError):
    status_code = 400


class WorkspaceConflict(WorkspaceError):
    status_code = 409


class WorkspaceValidationError(WorkspaceError):
    status_code = 422


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def _clip(text: Any, limit: int) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _compact(text: str) -> str:
    return re.sub(r"[\s，。；;、,！？!?：:\"'“”‘’()（）\[\]【】]+", "", text or "").casefold()


def _require_text(
    value: Any,
    field: str,
    *,
    required: bool = False,
    max_len: Optional[int] = None,
    allow_empty: bool = False,
) -> Optional[str]:
    if value is None:
        if required:
            raise WorkspaceValidationError(f"{field}不能为空")
        return None
    if not isinstance(value, str):
        raise WorkspaceValidationError(f"{field}必须为字符串")
    text = value.strip()
    if not text:
        if required or not allow_empty:
            if required:
                raise WorkspaceValidationError(f"{field}不能为空")
        return ""
    if max_len is not None and len(text) > max_len:
        raise WorkspaceValidationError(f"{field}长度不能超过{max_len}个字符")
    return text


def _normalize_tags(value: Any) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise WorkspaceValidationError("tags 必须为字符串数组")
    result: List[str] = []
    seen = set()
    for item in value:
        if not isinstance(item, str):
            raise WorkspaceValidationError("tags 必须为字符串数组")
        tag = item.strip()
        if not tag:
            continue
        if tag in seen:
            continue
        seen.add(tag)
        result.append(tag)
    return result


def _favorite_tags(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(x) for x in value if x is not None]
    return []


def _validate_positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise WorkspaceValidationError(f"{field}必须为正整数")
    return value


def _optional_positive_int(value: Any, field: str) -> Optional[int]:
    if value is None:
        return None
    return _validate_positive_int(value, field)


def _parse_int_param(
    value: Optional[str],
    field: str,
    default: int,
    *,
    minimum: int,
    maximum: Optional[int] = None,
) -> int:
    if value is None or str(value).strip() == "":
        return default
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise WorkspaceValidationError(f"{field} 必须为整数")
    if parsed < minimum:
        raise WorkspaceValidationError(f"{field} 不能小于{minimum}")
    if maximum is not None and parsed > maximum:
        raise WorkspaceValidationError(f"{field} 不能大于{maximum}")
    return parsed


def _parse_bool_param(value: Optional[Any], field: str) -> Optional[bool]:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text == "":
        return None
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    raise WorkspaceValidationError(f"{field} 必须为 true 或 false")


def _resolve_list_window(
    limit: int,
    offset: int,
    page: Optional[int],
    page_size: Optional[int],
    *,
    default_limit: int,
) -> Tuple[int, int, int, int, bool]:
    """统一旧 offset/limit 与新 page/page_size 两种分页窗口。

    只要传入 page 或 page_size 就进入页码模式（page 默认 1，page_size 默认
    该列表的旧默认 limit），优先于 offset/limit；返回
    ``(offset, limit, page, page_size, page_mode)``。旧 offset/limit 模式保持既有
    响应形状（不追加字段）；只有 page/page_size 模式才附带 page/page_size/has_more。
    """
    limit_value = int(limit)
    offset_value = int(offset)
    if page is None and page_size is None:
        offset_value = max(0, offset_value)
        limit_value = max(1, limit_value)
        page_value = offset_value // limit_value + 1
        return offset_value, limit_value, page_value, limit_value, False
    if page is None:
        page_value = 1
    else:
        if isinstance(page, bool):
            raise WorkspaceValidationError("page 必须为整数")
        try:
            page_value = int(page)
        except (TypeError, ValueError) as exc:
            raise WorkspaceValidationError("page 必须为整数") from exc
        if page_value < 1:
            raise WorkspaceValidationError("page 不能小于1")
    if page_size is None:
        page_size_value = int(default_limit)
    else:
        if isinstance(page_size, bool):
            raise WorkspaceValidationError("page_size 必须为整数")
        try:
            page_size_value = int(page_size)
        except (TypeError, ValueError) as exc:
            raise WorkspaceValidationError("page_size 必须为整数") from exc
        if page_size_value < 1:
            raise WorkspaceValidationError("page_size 不能小于1")
        if page_size_value > 100:
            raise WorkspaceValidationError("page_size 不能大于100")
    return (
        (page_value - 1) * page_size_value,
        page_size_value,
        page_value,
        page_size_value,
        True,
    )


def _bool_field(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise WorkspaceValidationError(f"{field} 必须为布尔值")
    return value


def _progress_field(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise WorkspaceValidationError("progress 必须为 0 到 100 之间的整数")
    if value < 0 or value > 100:
        raise WorkspaceValidationError("progress 必须在 0 到 100 之间")
    return value


# ---------------------------------------------------------------------------
# 文本清理 / 结论卡生成（纯函数，可单测）
# ---------------------------------------------------------------------------

_FENCED_CODE_RE = re.compile(r"```[^\n]*\n?.*?(?:```|\Z)", re.S)
_IMG_MARKDOWN_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK_MARKDOWN_RE = re.compile(r"\[([^\]]+)\]\(([^)]*)\)")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_URL_RE = re.compile(r"(?i)\b(?:https?|ftp|file)://[^\s，。；;、,）)\]】\"'<>!?！？]+")
_WINDOWS_PATH_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s，。；;、,）)\]】\"'<>!?！？:]*"
)
_UNC_PATH_RE = re.compile(r"\\\\[^\s，。；;、,）)\]】\"'<>!?！？:]+")
_UNIX_PATH_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:/(?:app|api|backend|frontend|src|services?|models?|schemas?|"
    r"routers?|controllers?|views?|components?|utils?|lib|configs?|scripts?|tests?|deploy|"
    r"docker|logs?|tmp|temp|var|etc|home|usr|opt|data|mnt|root|proc|storage|uploads?|"
    r"exports?|node_modules|\.venv|venv)(?:/[^\s/，。；;、,）)\]】\"'<>!?！？:]+)*/?)"
)
# 上一行只覆盖已知目录根；下面补全任意绝对路径（须以 / 开头且至少两段）。
_UNIX_ANY_PATH_RE = re.compile(
    r"(^|[\s:：,，;；(（\[【\"'`])(/[^\s/，。；;、,）)\]】\"'<>!?！？:]+"
    r"(?:/[^\s/，。；;、,）)\]】\"'<>!?！？:]+)+/?)"
)
_REL_PATH_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_.-])(?:\.{1,2}[\\/]|(?:backend|frontend|apps|src|app|api|services?|"
    r"models?|schemas?|routers?|controllers?|views?|components?|utils?|lib|configs?|"
    r"scripts?|tests?|deploy|docker|logs?|tmp|temp|var|etc|home|usr|opt|data|mnt|root|"
    r"proc|storage|uploads?|exports?|node_modules|\.venv|venv)[\\/])"
    r"[^\s，。；;、,）)\]】\"'<>!?！？:]+"
)
_FILE_NAME_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_.-])[A-Za-z0-9_.-]+\.(?:py|pyc|pyo|pyi|js|jsx|mjs|cjs|ts|tsx|vue|"
    r"json|ya?ml|toml|ini|cfg|conf|sh|ps1|bat|cmd|sql|db|sqlite|sqlite3|env|lock|log|txt|"
    r"md|markdown|html?|css|scss|less|java|go|rs|cpp|cc|cxx|hpp|h|php|rb|kt|swift|xml|"
    r"properties|cs)(?![A-Za-z0-9_])"
)
_DOTTED_MODULE_RE = re.compile(
    r"(?i)\b(?:app|backend|frontend|services?|models?|schemas?|routers?|controllers?|utils?|"
    r"configs?|providers?|repositories?)\.[A-Za-z_][A-Za-z0-9_.]*"
)
_TOOL_NAME_RE = re.compile(
    r"(?i)\b(?:[a-z][a-z0-9]*_[a-z0-9_]+|"
    r"(?:search|query|get|fetch|retrieve|call|invoke|read|write|update|create|list|lookup|check)"
    r"[A-Z][A-Za-z0-9]+|"
    r"[A-Z][A-Za-z0-9]*(?:Service|Agent|Provider|Manager|Repository|Handler|Controller|Schema|"
    r"DTO|Tool|Client|Pipeline|Retriever|Analyzer|Router|Usage))\b"
)
_INTERNAL_LEAK_RE = re.compile(
    r"(?i)(?:traceback|token\s*usage|tokenusage|内部推理|内部思考|思考过程|推理过程|思维链|"
    r"chain[- ]?of[- ]?thought|reasoning_content|工具日志|工具调用|调用工具|工具返回|工具名称|"
    r"工具名|系统提示|系统提示词|提示词|\bprompt\b|stack\s*trace|堆栈|源码|源代码|代码实现|"
    r"内部实现|内部细节|实现细节|(?:日志|文件|源码|代码|配置)(?:的)?(?:位置|路径)|"
    r"(?:位置|路径)\s*[:：]|file\s*\"|\.py\b|\.log\b|\.ts\b|\.vue\b|/app/|/api/|backend/|"
    r"services?/|models?/)"
)


def _is_local_link_target(target: str) -> bool:
    t = (target or "").strip().strip("<>").lower()
    if not t:
        return True
    if t.startswith(("#", "mailto:", "tel:")):
        return False
    if re.match(r"^(?:[a-z]:[\\/]|\\\\|/|\./|\.\./|file:)", t):
        return True
    if re.match(
        r"^(?:backend|frontend|apps|src|app|api|services?|models?|schemas?|routers?|"
        r"controllers?|views?|components?|utils?|lib|configs?|scripts?|tests?|deploy|docker|"
        r"logs?|tmp|var|etc|home|usr|opt|data|storage|uploads?|exports?)(?:/|\\|$)",
        t,
    ):
        return True
    return bool(
        re.search(
            r"\.(?:py|js|jsx|ts|tsx|vue|json|ya?ml|toml|ini|cfg|conf|sh|ps1|bat|sql|db|log|"
            r"txt|md|html?|css|java|go|rs|php|rb)(?:$|[?#])",
            t,
        )
    )


def _replace_markdown_links(text: str) -> str:
    def repl(match: re.Match) -> str:
        label = match.group(1) or ""
        target = match.group(2) or ""
        if _is_local_link_target(target):
            # 本地/内部路径链接整条移除，不留下路径，也不留“见文档”这类空壳。
            return ""
        label = re.sub(r"[*_~`]+", "", label).strip()
        return label

    return _LINK_MARKDOWN_RE.sub(repl, text)


def _strip_emphasis(text: str) -> str:
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"__(.*?)__", r"\1", text)
    text = re.sub(r"~~(.*?)~~", r"\1", text)
    text = re.sub(r"(?<!\*)\*(?!\*)([^*\n]+?)(?<!\*)\*(?!\*)", r"\1", text)
    text = re.sub(r"(?<![\w])_([^_\n]+?)_(?![\w])", r"\1", text)
    text = re.sub(r"`+([^`]*)`+", r"\1", text)
    for token in ("**", "__", "~~", "`"):
        text = text.replace(token, "")
    return text


def _strip_paths(text: str) -> str:
    text = str(text or "")
    # Markdown 本地链接必须先于通用 URL/路径清理处理。
    text = _IMG_MARKDOWN_RE.sub("", text)
    text = _replace_markdown_links(text)
    text = _strip_emphasis(text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = _URL_RE.sub(" ", text)
    text = _WINDOWS_PATH_RE.sub(" ", text)
    text = _UNC_PATH_RE.sub(" ", text)
    # 通用绝对路径需保留开头分隔符；逐个回调替换。
    text = _UNIX_ANY_PATH_RE.sub(lambda m: m.group(1), text)
    text = _UNIX_PATH_RE.sub(" ", text)
    text = _REL_PATH_RE.sub(" ", text)
    text = _FILE_NAME_RE.sub(" ", text)
    text = _DOTTED_MODULE_RE.sub(" ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s+([，。；;、,！？!?）)\]】])", r"\1", text)
    text = re.sub(r"([（(【\[])\s+", r"\1", text)
    return text.strip()


def _clean_inline(raw_line: str) -> str:
    text = raw_line.strip()
    text = re.sub(r"^>\s*", "", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = _IMG_MARKDOWN_RE.sub("", text)
    text = _replace_markdown_links(text)
    text = _strip_emphasis(text)
    text = re.sub(r"\s*\|\s*", " ", text)
    text = text.strip()
    if not text or re.fullmatch(r"[-*_=]{3,}", text):
        return ""
    text = _strip_paths(text)
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text


def _remove_code_blocks_and_tracebacks(text: str) -> str:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _FENCED_CODE_RE.sub("\n", text)
    out: List[str] = []
    in_traceback = False
    for line in text.splitlines():
        stripped = line.strip()
        if re.match(r"^Traceback \(most recent call last\):", stripped):
            in_traceback = True
            continue
        if in_traceback:
            if not stripped:
                in_traceback = False
                continue
            if (
                line[:1] in (" ", "\t")
                or stripped.startswith('File "')
                or stripped.startswith("During handling of the above exception")
                or stripped.startswith("The above exception was the direct cause")
                or re.match(r"^[A-Za-z_][\w.]*(?:Error|Exception|Warning):", stripped)
            ):
                continue
            in_traceback = False
        out.append(line)
    return "\n".join(out)


_LIST_MARKER_RE = re.compile(
    r"^\s*(?:[-*+•]\s+|\d{1,2}[.)、]\s*|[（(]\d{1,2}[)）]\s*)"
)
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|\-]+\|?\s*$")
_SECTION_TITLE_RE = re.compile(
    r"^(?:可能的?原因|根本原因|主要原因|故障原因|原因分析|原因|根因|排查步骤|处理步骤|"
    r"解决步骤|操作步骤|下一步|建议|处理建议|排查建议|解决方案|处理方法|应对措施|"
    r"注意事项|总结|结论|诊断结论|分析|后续|后续建议|验证方法|预防措施)(?:如下|如下所示)?$"
)
_CAUSE_LABEL_RE = re.compile(
    r"(?:可能的?原因|根本原因|主要原因|故障原因|原因分析|原因|根因)\s*"
    r"(?:(?:可能|大概|也许)?(?:是|为|在于)|"
    r"(?:如下|包括|有)(?:如下(?:所示)?|以下几种|以下几点|几点|以下(?:几点|原因|内容)?)?|"
    r"[:：])\s*[:：]?\s*(.*)$"
)
_CAUSE_INTRO_RE = re.compile(
    r"(?:如下(?:所示)?|"
    r"包括(?:如下(?:所示)?|以下几种|以下几点|几点|以下(?:几点|原因|内容)?)?|"
    r"有(?:如下(?:所示)?|以下几种|以下几点|几点|以下(?:几点|原因|内容)?)?|"
    r"以下几点|以下(?:几点|原因|内容)?|具体如下)"
)
_UNCERTAIN_RE = re.compile(
    r"(?:信息不足|信息有限|信息不够|信息较少|无法确定|不能确定|无法判断|不能判断|"
    r"难以确定|难以判断|不太确定|不确定|需要补充|需补充|请补充|请提供|请说明|请描述|"
    r"缺少|缺乏|尚未提供|未提供|待进一步|需进一步|需要进一步|建议进一步|"
    r"进一步排查|进一步确认|进一步检查|待确认|待排查|原因不明|原因不详|无法得出|不足以判断|"
    r"暂无明确|暂无具体|尚无(?:明确|具体)?|无法明确|不能明确|无法确认|不能确认|"
    r"没有足够(?:的)?信息|无法给出|不能给出)"
)
_CAUSAL_RE = re.compile(
    r"(?:因为|由于|导致|引起|造成|引发|使得|致使|归因于|原因在于|原因是)"
)
_CAUSE_ACTION_CUT_RE = re.compile(
    r"[，,]\s*(?=(?:下一步|建议|请|可以先|可以尝试|可以|可|需要|应该|应当|务必|"
    r"首先|先|再|然后|最后|处理|检查|确认|排查|尝试|确保))"
)
_NARRATIVE_REPORT_RE = re.compile(
    r"^(?:(?:经(?:过)?|已)\s*(?:初步|进一步|现场|实际)?\s*"
    r"(?:检查|排查|确认|测试|观察|分析|诊断|验证)|"
    r"(?:检查|排查|确认|测试|观察|分析|诊断|验证)\s*"
    r"(?:发现|结果|显示|表明|后\s*(?:发现|结果|显示|表明|确认)))"
)
_ACTION_SECTION_RE = re.compile(
    r"^(?:下一步|建议|处理|排查|检查|确认|步骤|操作|解决方案|应对措施|后续|修复|执行)"
)
_ACTION_CUE_RE = re.compile(
    r"(?:下一步|建议|处理|排查|检查|确认|步骤|操作|解决方案|应对措施|后续|"
    r"请|先|再|然后|需要|应该|应当|尝试|务必|确保|可以|最好|试着|"
    r"进一步|继续|尽快|及时|重点)"
)
_ACTION_VERB_RE = re.compile(
    r"(?:检查|确认|核对|排查|查看|观察|测试|测量|尝试|重启|重新启动|重新|更换|替换|"
    r"修复|升级|更新|回退|清理|清除|重置|恢复|关闭|开启|打开|断开|连接|插紧|拔插|"
    r"上电|断电|供电|配置|调整|设置|固定|导出|上传|下载|提供|补充|记录|保存|对比|"
    r"比较|验证|联系|咨询|反馈|报告|提交|登录|进入|点击|选择|运行|执行|停止|启动|"
    r"安装|卸载|刷机|格式化|备份|锁定|解锁|报警)"
)
_IMPERATIVE_START_RE = re.compile(
    r"^(?:(?:您|你|用户)\s*)?(?:(?:请|先|再|然后|首先|其次|最后|建议|可以|可|需要|"
    r"应该|应当|务必|尝试|最好|试着|还要|也要|进一步|继续|尽快|及时)\s*[:：，,]?\s*"
    r"(?:您|你|用户)?\s*)*(?:"
    + _ACTION_VERB_RE.pattern
    + r")"
)
_GREETING_TOKENS = (
    "非常抱歉给您带来不便",
    "抱歉给您带来不便",
    "感谢您的耐心等待",
    "感谢您的咨询",
    "感谢咨询",
    "感谢您的理解",
    "请问还有什么可以帮您",
    "请问有什么可以帮您",
    "还有什么可以帮您",
    "有什么可以帮您",
    "随时联系我们",
    "随时联系",
    "祝您生活愉快",
    "祝您工作顺利",
    "您好",
    "你好",
    "哈喽",
    "嗨",
    "hello",
    "hi",
    "hey",
    "感谢您",
    "感谢",
    "谢谢",
    "多谢",
    "非常抱歉",
    "很抱歉",
    "抱歉",
    "给您带来不便",
    "好的",
    "收到",
    "明白了",
    "明白",
    "知道了",
    "不客气",
    "再见",
    "拜拜",
    "okay",
    "ok",
    "嗯",
    "哦",
    "呀",
    "呢",
    "吧",
    "啦",
    "啊",
    "请",
    "您",
    "你",
    "的",
    "了",
    "吗",
    "！",
    "!",
    "。",
    ".",
    "，",
    ",",
    "？",
    "?",
    "~",
    "～",
    "、",
    " ",
    "：",
    ":",
)


def _is_greeting_only(text: str) -> bool:
    remainder = re.sub(r"\s+", "", str(text or "")).casefold()
    if not remainder:
        return True
    # 去掉标点后再做 token 剥离，避免标点组合干扰。
    remainder = re.sub(r"[！!。.,，？?~～、：:；;\"'“”‘’()（）\[\]【】]+", "", remainder)
    changed = True
    while changed and remainder:
        changed = False
        for token in _GREETING_TOKENS:
            t = token.casefold().strip()
            if not t or t in ("！", "!", "。", ".", "，", ",", "？", "?", "~", "～", "、", "：", ":"):
                continue
            if remainder.startswith(t):
                remainder = remainder[len(t):]
                changed = True
                break
    return remainder == ""


def _split_sentences(text: str) -> List[str]:
    text = str(text or "")
    parts = re.split(
        r"(?<=[。！？!?；;])\s*|(?<=[.!?])\s+(?=[A-Z\u4e00-\u9fff“\"(（])|\n+",
        text,
    )
    return [p.strip() for p in parts if p and p.strip()]


def _parse_entries(raw_answer: str) -> List[Dict[str, Any]]:
    cleaned = _remove_code_blocks_and_tracebacks(raw_answer)
    entries: List[Dict[str, Any]] = []
    for raw_line in cleaned.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if _TABLE_SEP_RE.match(stripped) and ("|" in stripped or "-" in stripped):
            continue
        md_heading = bool(_MD_HEADING_RE.match(raw_line))
        work = stripped
        if md_heading:
            work = _MD_HEADING_RE.sub("", raw_line).strip()
        work = re.sub(r"^>\s*", "", work)
        is_list = False
        m = _LIST_MARKER_RE.match(work)
        if m:
            is_list = True
            work = work[m.end():].strip()
            work = re.sub(r"^\[[ xX]\]\s*", "", work)
        pseudo_heading = bool(
            re.match(r"^\*\*[^*]+\*\*\s*[:：]?$", work)
            or re.match(r"^__[^_]+__\s*[:：]?$", work)
        )
        text = _clean_inline(work)
        if not text:
            continue
        is_heading = bool(md_heading or pseudo_heading)
        if not is_heading and not is_list:
            if (
                len(text) <= 40
                and text.endswith(("：", ":"))
                and not re.search(r"[。！？!?；;]", text)
            ):
                is_heading = True
            elif (
                len(text) <= 24
                and _SECTION_TITLE_RE.fullmatch(text.strip("：: "))
            ):
                is_heading = True
        entries.append(
            {
                "text": text,
                "heading": is_heading,
                "list": is_list,
            }
        )
    return entries


def _strip_cause_prefix(text: str) -> str:
    value = text.strip()
    value = re.sub(
        r"^(?:可能原因|根本原因|主要原因|故障原因|原因分析|原因|根因)"
        r"\s*(?:是|为|在于|[:：])?\s*",
        "",
        value,
    )
    # “原因是：电源老化”第一步只消费一个“是”，这里再去掉紧随的冒号。
    value = value.lstrip(" \t\r\n：:")
    value = re.sub(r"^(?:可能|也许|或许)\s*(?:是|为|由于)?\s*", "", value)
    return value.strip(" \t\r\n。；;，,")


def _trim_cause_clause(text: str) -> str:
    """只保留原因分句，避免把同一行后续的行动建议拼进 likely_cause。"""

    value = str(text or "").strip()
    value = re.split(r"[。！？!?；;]", value, maxsplit=1)[0].strip()
    value = _CAUSE_ACTION_CUT_RE.split(value, maxsplit=1)[0].strip()
    return value.strip(" \t\r\n，,、;；:：")


def _is_vague_cause(text: str) -> bool:
    value = str(text or "").strip()
    compact = _compact(value)
    if not compact or len(compact) < 2:
        return True
    if _UNCERTAIN_RE.search(value):
        return True
    if re.fullmatch(
        r"(?:可能|也许|大概|或许|不确定|未知|待定|暂无|没有|无|需进一步排查|需进一步确认|"
        r"需要进一步排查|待排查|待确认|无法判断|无法确定|如下|包括|有以下几点|以下几点|以下|"
        r"不详|不明|未知)+",
        compact,
    ):
        return True
    # 仅把纯引导语（如“可能导致故障”）视为空泛；具体候选句
    # “可能导致设备无法启动”必须保留，不能被前缀规则误杀。
    if re.fullmatch(
        r"^(?:以下|下列|上述|这些|多种|其他|一些)?(?:因素|原因|情况|问题)?"
        r"(?:都)?(?:可能|也许|或许)?(?:会)?(?:导致|引起|造成|引发)"
        r"(?:故障|问题|情况|异常|原因)?(?:[：:，,]?)$",
        compact,
    ):
        return True
    return False


def _is_cause_intro(text: str) -> bool:
    value = str(text or "").strip().strip(" \t\r\n：:。；;，,")
    return not value or bool(_CAUSE_INTRO_RE.fullmatch(value))


def _collect_cause_after(
    entries: Sequence[Dict[str, Any]], index: int
) -> Optional[str]:
    """收集标题/引导句之后的原因：优先相邻列表，其次紧邻说明段落。"""

    parts: List[str] = []
    j = index + 1
    # 列表形式：最多拼三条，遇到另一个标题或普通段落即停止。
    while j < len(entries) and len(parts) < 3:
        nxt = entries[j]
        if nxt["heading"] or not nxt["list"]:
            break
        item = _trim_cause_clause(_strip_cause_prefix(nxt["text"]))
        if item:
            parts.append(item)
        j += 1
    if not parts and j < len(entries):
        # 普通段落形式：“可能原因：\n电源老化导致……”。只取紧邻段落的
        # 第一条具体句，避免把下一节的无关内容误当作原因。
        nxt = entries[j]
        if not nxt["heading"] and not nxt["list"]:
            for sentence in _split_sentences(nxt["text"]):
                item = _trim_cause_clause(_strip_cause_prefix(sentence))
                if item and not _is_vague_cause(item):
                    parts.append(item)
                    break
    if not parts:
        return None
    candidate = "；".join(parts)
    if _is_vague_cause(candidate):
        return None
    return _clip(candidate, 120)


def _extract_cause(entries: Sequence[Dict[str, Any]]) -> Optional[str]:
    labeled: List[str] = []
    causal: List[str] = []
    for index, entry in enumerate(entries):
        text = entry["text"]
        if entry["heading"]:
            # 标题型“可能原因：”后面紧跟列表：把列表项作为原因内容。
            title_match = re.match(
                r"^(?:可能的?原因|根本原因|主要原因|故障原因|原因分析|原因|根因)\s*[:：]?\s*(.*)$",
                text,
            )
            rest = (title_match.group(1) if title_match else "").strip()
            if title_match:
                if _is_cause_intro(rest):
                    candidate = _collect_cause_after(entries, index)
                    if candidate:
                        labeled.append(candidate)
                else:
                    # 标题行内含具体原因（含加粗整行“**可能原因：电源老化**”）。
                    candidate = _trim_cause_clause(_strip_cause_prefix(rest))
                    if candidate and not _is_vague_cause(candidate):
                        labeled.append(_clip(candidate, 120))
            continue

        match = _CAUSE_LABEL_RE.search(text)
        if match:
            rest = match.group(1).strip()
            if _is_cause_intro(rest):
                candidate = _collect_cause_after(entries, index)
                if candidate:
                    labeled.append(candidate)
            else:
                candidate = _trim_cause_clause(_strip_cause_prefix(rest))
                if candidate and not _is_vague_cause(candidate):
                    labeled.append(_clip(candidate, 120))

    if labeled:
        return labeled[0]

    for entry in entries:
        if entry["heading"]:
            continue
        for sentence in _split_sentences(entry["text"]):
            if not _CAUSAL_RE.search(sentence):
                continue
            if _is_vague_cause(sentence):
                continue
            if sentence.rstrip().endswith(("？", "?")):
                continue
            causal.append(_clip(sentence, 120))
            if len(causal) >= 1:
                break
        if causal:
            break
    return causal[0] if causal else None


def _looks_like_section_header(text: str) -> bool:
    value = text.strip()
    if re.fullmatch(r"[^。！？!?]{1,40}", value) and value.endswith(("：", ":")):
        return True
    if len(value) <= 24 and _SECTION_TITLE_RE.fullmatch(value.strip("：: ")):
        return True
    return False


def _strip_step_label(text: str) -> str:
    value = text.strip()
    value = re.sub(
        r"^(?:步骤\s*\d+\s*[:：]?|(?:下一步|建议|处理|排查|检查|确认)(?:步骤)?\s*[:：])\s*",
        "",
        value,
    )
    value = re.sub(r"^[：:]\s*", "", value)
    return value.strip(" \t\r\n")


def _is_conclusive_statement(text: str) -> bool:
    """判断是否为原因结论或排查结果陈述，避免被误当成可执行建议。"""

    value = text.strip()
    if not value:
        return False
    if _NARRATIVE_REPORT_RE.match(value):
        return True
    if _CAUSE_LABEL_RE.search(value) and not _IMPERATIVE_START_RE.match(value):
        return True
    return False


def _looks_actionable(text: str) -> bool:
    value = text.strip()
    if not value:
        return False
    if _is_conclusive_statement(value):
        return False
    if _IMPERATIVE_START_RE.match(value):
        return True
    if _ACTION_CUE_RE.search(value) and _ACTION_VERB_RE.search(value):
        return True
    return False


def _step_from_sentence(sentence: str) -> str:
    value = sentence.strip()
    if not value:
        return ""
    # “排查发现模块老化”“经检查，供电正常”是结果陈述，不是待执行动作。
    if not _is_conclusive_statement(value) and _IMPERATIVE_START_RE.match(value):
        return value
    # 在“由于……，建议更换电源。”中截取从“建议”开始的可执行分句。
    for cue in re.finditer(
        r"(?:下一步|建议|请|可以先|可以尝试|可以|需要|应该|应当|务必|最好|尝试|先|再|然后|"
        r"进一步|继续|尽快|及时|尽量)",
        value,
    ):
        tail = value[cue.start():].strip()
        if _IMPERATIVE_START_RE.match(tail):
            return tail
    return ""


def _extract_steps(entries: Sequence[Dict[str, Any]]) -> List[str]:
    steps: List[str] = []

    def add(candidate: str) -> None:
        candidate = _strip_step_label(candidate)
        candidate = candidate.strip(" \t\r\n")
        candidate = _strip_paths(candidate)
        candidate = _clip(candidate, 160)
        if not candidate:
            return
        if len(candidate) < 2:
            return
        key = _compact(candidate)
        if not key:
            return
        if any(_compact(existing) == key for existing in steps):
            return
        if len(steps) < 3:
            steps.append(candidate)

    in_action_section = False
    for entry in entries:
        text = entry["text"]
        is_list = bool(entry["list"])
        header_like = bool(entry["heading"]) or (
            not is_list and _looks_like_section_header(text)
        )
        if header_like:
            title = text.strip("：: ")
            if re.match(r"^(?:可能的?原因|根本原因|主要原因|故障原因|原因分析|根因)", title):
                in_action_section = False
                continue
            if (
                _ACTION_SECTION_RE.match(title)
                or "步骤" in title
                or "下一步" in title
                or "建议" in title
                or "处理" in title
                or "排查" in title
                or "检查" in title
            ):
                in_action_section = True
                # 行内 “下一步：检查电源” 的情况（以冒号结尾时一般无内联内容）。
                if text.endswith(("：", ":")):
                    continue
            else:
                in_action_section = False
                continue
            # 标题行带内联内容时继续按普通句子/列表分析。
        if is_list:
            candidate = _strip_step_label(text)
            if _is_conclusive_statement(candidate):
                extracted = _step_from_sentence(candidate)
                if extracted:
                    add(extracted)
                continue
            if in_action_section or _looks_actionable(candidate):
                add(candidate)
            continue
        for sentence in _split_sentences(text):
            # 无论是否在行动章节，先截取“由于……，建议……”中的建议分句；
            # 其余内容必须通过“可执行句”判断，不能把排查结果当步骤。
            extracted = _step_from_sentence(sentence)
            if extracted:
                add(extracted)
            elif in_action_section or _looks_actionable(sentence):
                if not _is_conclusive_statement(sentence):
                    add(sentence)
        if len(steps) >= 3:
            break
    return steps[:3]


def _completeness_label(level: str) -> str:
    return _COMPLETENESS_LABELS.get(level, "不足")


def _resolve_completeness_level(data: Dict[str, Any]) -> str:
    """读取完整度等级；旧缓存只有 confidence 字段时仅作只读兼容映射。"""

    level = data.get("completeness_level")
    if level in COMPLETENESS_LEVELS:
        return str(level)
    legacy = data.get("confidence")  # deprecated：旧版结论缓存字段，不再对外返回
    if legacy in COMPLETENESS_LEVELS:
        return str(legacy)
    return "low"


def _evidence_for_low(raw_content: str) -> List[str]:
    items = ["补充设备型号与故障现象", "提供故障前后日志或截图"]
    if not re.search(r"(?:报错|错误码|错误信息|故障码|异常码|错误日志)", raw_content):
        items.append("提供完整报错信息或故障码")
    return items[:3]


def generate_conclusion(content: str, message_id: int = 0) -> Dict[str, Any]:
    """从助手回答生成结论卡。纯本地规则，不调用 LLM、不访问文件系统。"""

    raw_content = str(content or "")
    entries = _parse_entries(raw_content)
    cleaned_text = "\n".join(e["text"] for e in entries)

    # 1) summary：首个实质句（跳过标题与纯问候句）。
    summary = ""
    for entry in entries:
        if entry["heading"]:
            continue
        for sentence in _split_sentences(entry["text"]):
            candidate = re.sub(
                r"^(?:诊断结论|分析结论|核心结论|结论|总结|概述|回答|答复)\s*[:：]\s*",
                "",
                sentence,
            ).strip()
            if not candidate or _is_greeting_only(candidate):
                continue
            if _SECTION_TITLE_RE.fullmatch(candidate.strip("：: ")):
                continue
            summary = _clip(candidate, 120)
            break
        if summary:
            break

    # 2) 原因：显式“可能原因/原因”优先，其次“由于/因为/导致”句。
    cause = _extract_cause(entries)
    steps = _extract_steps(entries)

    # 3) 寒暄 / 信息不足 / 明确原因与步骤 -> 回答完整度：高（完整）/中（部分）/低（不足）。
    #    这里衡量的是回答是否给出了具体原因与可执行步骤，不代表回答内容一定正确。
    sentences = [s for e in entries if not e["heading"] for s in _split_sentences(e["text"])]
    sentences = [s for s in sentences if s.strip()]
    all_greeting = bool(sentences) and all(_is_greeting_only(s) for s in sentences)
    if not cleaned_text.strip():
        all_greeting = True
    uncertain = bool(_UNCERTAIN_RE.search(cleaned_text))
    has_concrete_cause = bool(cause)
    has_steps = bool(steps)

    if all_greeting:
        completeness = "low"
        completeness_basis = "回答仅为问候或泛化表述，没有可提取的诊断要点"
    elif uncertain and not has_concrete_cause:
        completeness = "low"
        completeness_basis = "回答表示信息不足，未给出可确认的具体原因"
    elif has_concrete_cause and has_steps:
        # 已经给出明确根因与可执行步骤时，“若仍……请提供日志”等补充说明
        # 只是后续兜底，不应把结论卡降为“不足”。
        completeness = "high"
        completeness_basis = "已给出具体原因与可执行步骤"
    elif has_concrete_cause:
        completeness = "medium"
        completeness_basis = "已给出具体原因，但缺少可执行步骤"
    elif has_steps and not uncertain:
        completeness = "medium"
        completeness_basis = "已给出可执行步骤，但缺少具体原因"
    else:
        completeness = "low"
        completeness_basis = "缺少具体原因与可执行步骤"

    if not summary:
        if all_greeting:
            summary = "当前回答仅为问候或泛化表述，未给出具体故障结论"
        else:
            summary = "暂无可提取的诊断结论"

    if not cause:
        if uncertain:
            cause = "现有信息不足，暂无法确定具体原因"
        else:
            cause = "暂无法确定具体原因，需要进一步排查"

    evidence_needed: List[str] = []
    if completeness == "low":
        evidence_needed = _evidence_for_low(cleaned_text)
        if not steps:
            # 回答完整度不足且没有明确步骤时，把补证动作作为可执行的下一步。
            steps = list(evidence_needed[:3])
    elif uncertain and completeness != "high":
        evidence_needed = _evidence_for_low(cleaned_text)

    return {
        "message_id": int(message_id) if message_id is not None else 0,
        "summary": _clip(summary, 120),
        "likely_cause": _clip(cause, 120),
        "completeness_level": completeness,
        "completeness_label": _completeness_label(completeness),
        "completeness_basis": completeness_basis,
        "evidence_needed": evidence_needed[:3],
        "next_steps": [_clip(x, 160) for x in steps[:3]],
        "generated_at": _iso(utcnow()),
        "extraction_mode": EXTRACTION_MODE,
        "extraction_notice": EXTRACTION_NOTICE,
    }


# 便捷别名，便于调用方按语义选择命名。
build_conclusion = generate_conclusion


def _clean_customer_text(text: Any) -> str:
    """客户回复专用清洗：去路径、Markdown、内部工具名/推理痕迹与源码引用。"""

    value = _strip_paths(str(text or ""))
    value = re.sub(r"^#{1,6}\s*", "", value, flags=re.M)
    segments = re.split(
        r"(?<=[。！？!?；;])\s*|\n+|(?<=[.!?])\s+(?=[A-Z\u4e00-\u9fff])", value
    )
    kept: List[str] = []
    for segment in segments:
        piece = segment.strip()
        if not piece:
            continue
        if _INTERNAL_LEAK_RE.search(piece) or _TOOL_NAME_RE.search(piece):
            continue
        if _DOTTED_MODULE_RE.search(piece):
            continue
        kept.append(piece)
    cleaned = " ".join(kept).strip()
    # 最终兜底：即使前面拆句漏网，也不允许敏感 token 留在客户回复中。
    cleaned = _strip_paths(cleaned)
    cleaned = _TOOL_NAME_RE.sub("", cleaned)
    cleaned = _DOTTED_MODULE_RE.sub("", cleaned)
    cleaned = _INTERNAL_LEAK_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+([，。；;、,！？!?])", r"\1", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    # 去掉删除路径后留下的中文间空槽（如“检查 的配置”→“检查的配置”）。
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", cleaned)
    return cleaned


def _clean_action_text(value: Any) -> str:
    """快捷动作统一文本清洗：无敏感内容时只去路径，命中时整句过滤敏感片段。"""

    text = str(value or "").strip()
    if not text:
        return ""
    stripped = _strip_paths(text)
    if (
        _INTERNAL_LEAK_RE.search(stripped)
        or _TOOL_NAME_RE.search(stripped)
        or _DOTTED_MODULE_RE.search(stripped)
    ):
        return _clean_customer_text(text)
    stripped = re.sub(r"\s+([，。；;、,！？!?])", r"\1", stripped)
    stripped = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", stripped)
    return stripped.strip()


def _fallback_action_steps(conclusion: Dict[str, Any]) -> List[str]:
    """当回答中没有可安全展示的步骤时，根据结论给出可执行的排查建议。"""

    cause = _clean_action_text(conclusion.get("likely_cause"))
    completeness = _resolve_completeness_level(conclusion)
    cause_ok = (
        completeness in ("medium", "high")
        and bool(cause)
        and not _is_vague_cause(cause)
    )
    if cause_ok:
        safe_cause = _clip(cause.rstrip("。；; "), 36)
        return [
            f"确认“{safe_cause}”是否与现场现象一致",
            "记录故障复现步骤及最近一次正常工作时间",
            "若问题仍存在，请保留现场并联系技术支持",
        ]
    return [
        "确认设备型号与故障现象",
        "检查设备供电与连接状态",
        "提供故障前后的日志或截图",
    ]


def _action_steps(conclusion: Dict[str, Any], limit: int = 3) -> List[str]:
    """清洗并补足可执行步骤（最多 limit 条），避免草稿泄露内部信息。"""

    result: List[str] = []
    seen: set = set()

    def add(raw: Any) -> None:
        cleaned = _clean_action_text(raw)
        if not cleaned or len(cleaned) < 2:
            return
        key = _compact(cleaned)
        if not key or key in seen:
            return
        seen.add(key)
        result.append(_clip(cleaned, 160))

    for raw in list(conclusion.get("next_steps") or []):
        if len(result) >= limit:
            break
        add(raw)
    if len(result) < limit:
        for raw in list(conclusion.get("evidence_needed") or []):
            if len(result) >= limit:
                break
            add(raw)
    if len(result) < limit:
        for raw in _fallback_action_steps(conclusion):
            if len(result) >= limit:
                break
            add(raw)
    return result[:limit]


def _customer_steps(conclusion: Dict[str, Any]) -> List[str]:
    result: List[str] = []
    for raw in _action_steps(conclusion, limit=3):
        cleaned = _clean_customer_text(raw)
        cleaned = cleaned.strip(" \t\r\n。；;")
        if not cleaned or len(cleaned) < 2:
            continue
        if any(_compact(existing) == _compact(cleaned) for existing in result):
            continue
        result.append(_clip(cleaned, 160))
        if len(result) >= 3:
            break
    return result


def build_quick_action(
    action: str,
    conclusion: Dict[str, Any],
    *,
    question: Optional[str] = None,
) -> Dict[str, Any]:
    """生成需要用户确认的快捷动作草稿；纯函数，不落库、不发消息。"""

    if action not in ACTION_TYPES:
        raise WorkspaceValidationError(
            "不支持的快捷动作，仅支持：" + "、".join(ACTION_TYPES)
        )
    summary = str(conclusion.get("summary") or "").strip()
    cause = str(conclusion.get("likely_cause") or "").strip()
    completeness = _resolve_completeness_level(conclusion)
    next_steps = [str(x).strip() for x in (conclusion.get("next_steps") or []) if str(x).strip()]
    evidence_needed = [
        str(x).strip() for x in (conclusion.get("evidence_needed") or []) if str(x).strip()
    ]
    topic = (
        _clip(_clean_action_text(question), 40)
        if question and str(question).strip()
        else ""
    )
    requires_admin = action == "knowledge_draft"

    if action == "checklist":
        items = _action_steps(conclusion, limit=3)
        lines = []
        for item in items:
            lines.append(f"- [ ] {item}")
        content = "\n".join(lines) if lines else "- [ ] 确认设备型号与故障现象"
        title = ACTION_TITLES[action]
    elif action == "followup":
        safe_summary = _clean_action_text(summary)
        safe_cause = _clean_action_text(cause)
        lead = (
            f"关于你之前提到的“{topic}”"
            if topic
            else f"关于“{_clip(safe_summary, 36) or '当前问题'}”"
        )
        if completeness == "low":
            asks_list = []
            for raw in evidence_needed[:3]:
                cleaned = _clean_action_text(raw).rstrip("。；; ")
                if cleaned and len(cleaned) >= 2:
                    asks_list.append(cleaned)
            asks = "；".join(asks_list)
            if asks:
                content = f"{lead}，能否补充以下信息以便继续判断：{asks}？"
            else:
                content = f"{lead}，能否进一步说明具体故障现象、发生条件以及已经尝试过的排查步骤？"
        elif safe_cause and not _is_vague_cause(safe_cause):
            safe_steps = _action_steps(conclusion, limit=3)
            first_step = (
                safe_steps[0].rstrip("。；; ") if safe_steps else "完成建议的排查步骤"
            )
            content = (
                f"{lead}，若按建议（例如“{_clip(first_step, 60)}”）处理后仍未解决，"
                f"还需要检查哪些项目或提供哪些日志来确认“{_clip(safe_cause.rstrip('。；; '), 50)}”？"
            )
        else:
            content = f"{lead}，能否进一步说明具体原因、可执行的排查步骤以及还需要补充哪些信息？"
        content = _clip(content, 300)
        title = ACTION_TITLES[action]
    elif action == "customer_reply":
        safe_summary = _clean_customer_text(summary)
        safe_cause = _clean_customer_text(cause)
        steps = _customer_steps(conclusion)
        if completeness == "low" or not safe_summary:
            safe_summary = safe_summary or "关于您反馈的问题，目前掌握的信息还不足以给出确定结论。"
            lines = ["您好，感谢您的反馈。", safe_summary]
            if steps:
                lines.append("为便于继续排查，建议您先完成以下事项：")
                lines.extend(f"{idx}. {step}。" for idx, step in enumerate(steps, 1))
            else:
                lines.append("为便于继续排查，请补充设备型号、故障现象以及故障前后的日志或截图。")
            content = "\n".join(lines)
        else:
            lines = ["您好，感谢您的反馈。", f"问题概述：{safe_summary}"]
            if safe_cause and "暂无法确定" not in safe_cause and "信息不足" not in safe_cause:
                lines.append(f"可能原因：{safe_cause}")
            if steps:
                lines.append("建议您按以下步骤处理：")
                lines.extend(f"{idx}. {step}。" for idx, step in enumerate(steps, 1))
            else:
                lines.append("建议您先确认设备型号与故障现象，并保留故障前后的日志或截图，以便进一步协助您排查。")
            lines.append("如果按以上步骤处理后问题仍未解决，请提供设备型号及故障前后的日志或截图，我们会继续协助排查。")
            content = "\n".join(lines)
        content = _clean_customer_text(content)
        if not content:
            content = (
                "您好，感谢您的反馈。请补充设备型号、具体故障现象以及故障前后的日志或截图，以便我们继续排查。"
            )
        title = ACTION_TITLES[action]
    elif action == "knowledge_draft":
        # 知识库草稿仍需移除内部路径、工具名、思考过程和过程性日志信息。
        draft_steps = _action_steps(conclusion, limit=3)
        safe_summary = _clean_action_text(summary)
        safe_cause = _clean_action_text(cause)
        safe_evidence = []
        for raw in evidence_needed[:3]:
            cleaned = _clean_action_text(raw)
            if cleaned and len(cleaned) >= 2:
                safe_evidence.append(cleaned)
        lines = ["# 知识库草稿", "", "## 问题现象", safe_summary or "暂无"]
        if topic:
            lines.extend(["", "## 用户原始问题", topic])
        lines.extend(["", "## 可能原因", safe_cause or "暂无法确定具体原因"])
        lines.extend(["", "## 处理步骤"])
        if draft_steps:
            lines.extend(f"{idx}. {_clip(step, 160)}" for idx, step in enumerate(draft_steps, 1))
        else:
            lines.append("1. 暂未提取到明确处理步骤，建议由专业人员补充。")
        lines.extend(["", "## 待补充信息"])
        if safe_evidence:
            lines.extend(f"- {x}" for x in safe_evidence)
        else:
            lines.append("- 无")
        lines.extend(["", "## 审核状态", "- 草稿，待管理员审核后入库。"])
        content = "\n".join(lines)
        title = ACTION_TITLES[action]
    else:  # ticket_draft
        draft_steps = _action_steps(conclusion, limit=3)
        safe_summary = _clean_action_text(summary)
        safe_cause = _clean_action_text(cause)
        safe_evidence = []
        for raw in evidence_needed[:3]:
            cleaned = _clean_action_text(raw)
            if cleaned and len(cleaned) >= 2:
                safe_evidence.append(cleaned)
        lines = [
            "# 诊断摘要",
            "",
            f"**摘要标题**：{_clip(safe_summary or '设备故障待排查', 60)}",
            "",
            "**问题描述**",
            safe_summary or "用户未提供详细问题描述。",
        ]
        if topic:
            lines.extend(["", f"**用户原始问题**：{topic}"])
        lines.extend(
            [
                "",
                "**可能原因**",
                safe_cause or "暂无法确定具体原因。",
                "",
                "**建议处理步骤**",
            ]
        )
        if draft_steps:
            lines.extend(f"{idx}. {_clip(step, 160)}" for idx, step in enumerate(draft_steps, 1))
        else:
            lines.append("1. 进一步确认故障现象并补充日志信息。")
        lines.extend(["", "**待补充信息**"])
        if safe_evidence:
            lines.extend(f"- {x}" for x in safe_evidence)
        else:
            lines.append("- 暂无")
        lines.extend(
            [
                "",
                "**当前状态**：当前未接入工单系统，不会创建或提交工单。",
                "",
                f"**回答完整度**：{_completeness_label(completeness)}",
            ]
        )
        content = "\n".join(lines)
        title = ACTION_TITLES[action]

    return {
        "action": action,
        "title": title,
        "content": content,
        "requires_confirmation": True,
        "requires_admin": requires_admin,
    }


# ---------------------------------------------------------------------------
# 回答版本快照工具（纯函数）：版本下标与前端既有约定一致，0 起。
# ---------------------------------------------------------------------------


def _model_name(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:120]


def _version_entry(message: ChatMessage, index: int) -> Optional[Dict[str, Any]]:
    versions = message.versions
    if (
        isinstance(versions, list)
        and 0 <= index < len(versions)
        and isinstance(versions[index], dict)
    ):
        return versions[index]
    return None


def _active_version_index(message: ChatMessage) -> int:
    """当前展示的版本下标；无 versions 时当前正文即第 0 版。"""

    versions = message.versions if isinstance(message.versions, list) else []
    if not versions:
        return 0
    active = message.active_version
    if isinstance(active, int) and not isinstance(active, bool) and 0 <= active < len(versions):
        return active
    return 0


def _latest_version_index(message: ChatMessage) -> int:
    versions = message.versions if isinstance(message.versions, list) else []
    return max(len(versions) - 1, 0)


def _version_model(message: ChatMessage, index: int) -> Optional[str]:
    entry = _version_entry(message, index)
    model = entry.get("model") if entry is not None else None
    name = _model_name(model)
    if name:
        return name
    return _model_name(message.model)


def _version_content(message: ChatMessage, index: int) -> str:
    entry = _version_entry(message, index)
    content = entry.get("content") if entry is not None else None
    if not isinstance(content, str) or not content.strip():
        content = message.content
    return content if isinstance(content, str) else ""


# ---------------------------------------------------------------------------
# WorkspaceService
# ---------------------------------------------------------------------------


class WorkspaceService:
    def __init__(self, db: Session):
        self.db = db

    # ---- 通用持久化与归属校验 ----

    def _commit(self) -> None:
        try:
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def _rollback_quietly(self) -> None:
        try:
            self.db.rollback()
        except Exception:
            pass

    def _get_owned_message(
        self, session_id: int, message_id: int, user_id: int
    ) -> Tuple[Any, ChatMessage]:
        try:
            session = ChatService(self.db).get_session(session_id, user_id=user_id)
        except ValueError:
            raise WorkspaceNotFound("会话不存在")
        message = (
            self.db.query(ChatMessage)
            .filter(ChatMessage.id == message_id, ChatMessage.session_id == session_id)
            .first()
        )
        if message is None:
            raise WorkspaceNotFound("消息不存在")
        return session, message

    def _validate_message_links(
        self,
        user_id: int,
        session_id: Optional[int],
        message_id: Optional[int],
    ) -> Optional[ChatMessage]:
        """收藏/任务引用会话或消息时，校验归属与归属一致性；有消息时返回该消息。"""

        if session_id is None and message_id is None:
            return None
        if session_id is not None:
            try:
                ChatService(self.db).get_session(session_id, user_id=user_id)
            except ValueError:
                raise WorkspaceNotFound("会话不存在")
        if message_id is None:
            return None
        query = self.db.query(ChatMessage).filter(ChatMessage.id == message_id)
        if session_id is not None:
            query = query.filter(ChatMessage.session_id == session_id)
        message = query.first()
        if message is None:
            if session_id is not None:
                raise WorkspaceNotFound("消息不存在或不属于该会话")
            raise WorkspaceNotFound("消息不存在")
        # message_id 单独提供时，仍需验证其所在会话属于当前用户。
        try:
            ChatService(self.db).get_session(message.session_id, user_id=user_id)
        except ValueError:
            raise WorkspaceNotFound("消息不存在")
        return message

    def _get_owned_assistant_ready(
        self, session_id: int, message_id: int, user_id: int
    ) -> ChatMessage:
        _, message = self._get_owned_message(session_id, message_id, user_id)
        if message.role != "assistant":
            raise WorkspaceBadRequest("仅助手回答支持生成结论或快捷动作")
        if not message.content or not str(message.content).strip():
            raise WorkspaceBadRequest("回答内容为空，无法生成结论或快捷动作")
        return message

    # ---- 个人收藏 ----

    def _get_favorite(self, favorite_id: int, user_id: int) -> UserFavorite:
        favorite = (
            self.db.query(UserFavorite)
            .filter(UserFavorite.id == favorite_id, UserFavorite.user_id == user_id)
            .first()
        )
        if favorite is None:
            raise WorkspaceNotFound("收藏不存在")
        return favorite

    def _resolve_original_message(self, favorite: UserFavorite) -> Optional[ChatMessage]:
        """返回收藏关联的原消息（仅当仍存在、未软删除且归属该收藏用户）。"""

        if favorite.message_id is None:
            return None
        message = (
            self.db.query(ChatMessage)
            .filter(ChatMessage.id == favorite.message_id)
            .first()
        )
        if message is None:
            return None
        if favorite.session_id is not None and message.session_id != favorite.session_id:
            return None
        try:
            ChatService(self.db).get_session(message.session_id, user_id=favorite.user_id)
        except ValueError:
            return None
        return message

    def _original_version_state(self, favorite: UserFavorite) -> Dict[str, Any]:
        state: Dict[str, Any] = {
            "original_available": False,
            "latest_version": None,
            "latest_model": None,
            "has_newer_version": False,
        }
        message = self._resolve_original_message(favorite)
        if message is None:
            return state
        latest = _latest_version_index(message)
        state["original_available"] = True
        state["latest_version"] = latest
        state["latest_model"] = _version_model(message, latest)
        source_version = favorite.source_version
        state["has_newer_version"] = (
            isinstance(source_version, int)
            and not isinstance(source_version, bool)
            and latest > source_version
        )
        return state

    def _favorite_dict(self, favorite: UserFavorite) -> Dict[str, Any]:
        state = self._original_version_state(favorite)
        return {
            "id": favorite.id,
            "session_id": favorite.session_id,
            "message_id": favorite.message_id,
            "title": favorite.title,
            "question": favorite.question,
            "content": favorite.content,
            "excerpt": favorite.excerpt,
            "tags": _favorite_tags(favorite.tags),
            "device_model": favorite.device_model,
            "fault_code": favorite.fault_code,
            "note": favorite.note,
            "source_model": favorite.source_model,
            "source_version": favorite.source_version,
            "source_created_at": _iso(favorite.source_created_at),
            "latest_version": state["latest_version"],
            "has_newer_version": state["has_newer_version"],
            "latest_model": state["latest_model"],
            "original_available": state["original_available"],
            "created_at": _iso(favorite.created_at),
            "updated_at": _iso(favorite.updated_at),
        }

    def list_favorites(
        self,
        user_id: int,
        *,
        q: Optional[str] = None,
        device_model: Optional[str] = None,
        fault_code: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        page: Optional[int] = None,
        page_size: Optional[int] = None,
    ) -> Dict[str, Any]:
        offset_value, limit_value, page_value, page_size_value, with_page_meta = _resolve_list_window(
            limit, offset, page, page_size, default_limit=50,
        )
        query = self.db.query(UserFavorite).filter(UserFavorite.user_id == user_id)
        device_filter = (device_model or "").strip()
        fault_filter = (fault_code or "").strip()
        if device_filter:
            query = query.filter(UserFavorite.device_model == device_filter)
        if fault_filter:
            query = query.filter(UserFavorite.fault_code == fault_filter)
        rows = query.order_by(UserFavorite.updated_at.desc(), UserFavorite.id.desc()).all()
        needle = (q or "").strip().casefold()
        if needle:
            filtered: List[UserFavorite] = []
            for fav in rows:
                fields: List[str] = [
                    fav.title or "",
                    fav.question or "",
                    fav.content or "",
                    fav.excerpt or "",
                    " ".join(_favorite_tags(fav.tags)),
                    fav.device_model or "",
                    fav.fault_code or "",
                    fav.note or "",
                ]
                haystack = "\n".join(fields).casefold()
                if needle in haystack:
                    filtered.append(fav)
            rows = filtered
        total = len(rows)
        window = rows[offset_value: offset_value + limit_value]
        result: Dict[str, Any] = {
            "items": [self._favorite_dict(f) for f in window],
            "total": total,
        }
        if with_page_meta:
            result.update({
                "page": page_value,
                "page_size": page_size_value,
                "has_more": offset_value + len(window) < total,
            })
        return result

    def create_favorite(self, user_id: int, body: Dict[str, Any]) -> Dict[str, Any]:
        session_id = _optional_positive_int(body.get("session_id"), "session_id")
        message_id = _optional_positive_int(body.get("message_id"), "message_id")
        # 引用其他用户的会话/消息时优先按资源不存在处理；再做其余字段校验。
        message = self._validate_message_links(user_id, session_id, message_id)
        content = _require_text(body.get("content"), "收藏内容", allow_empty=True) or ""
        excerpt = _require_text(body.get("excerpt"), "摘要", allow_empty=True) or ""
        if not content.strip() and not excerpt.strip():
            raise WorkspaceValidationError("收藏内容或摘要不能为空")
        if not content.strip():
            content = excerpt.strip()
        title_raw = body.get("title")
        if title_raw is not None and not isinstance(title_raw, str):
            raise WorkspaceValidationError("title 必须为字符串")
        title = (title_raw or "").strip()
        if not title:
            title = content[:30]
        elif len(title) > FAVORITE_TITLE_MAX:
            raise WorkspaceValidationError(
                f"title 长度不能超过{FAVORITE_TITLE_MAX}个字符"
            )
        question = _require_text(body.get("question"), "question", allow_empty=True)
        tags = _normalize_tags(body.get("tags"))
        device_model = _require_text(
            body.get("device_model"), "device_model", max_len=FAVORITE_DEVICE_MAX, allow_empty=True
        )
        fault_code = _require_text(
            body.get("fault_code"), "fault_code", max_len=FAVORITE_FAULT_MAX, allow_empty=True
        )
        note = _require_text(body.get("note"), "note", allow_empty=True)
        # 快照来源只从原消息派生（与前端当前展示的 active 版本一致），不接受客户端指定。
        source_model: Optional[str] = None
        source_version: Optional[int] = None
        source_created_at: Optional[datetime] = None
        if message is not None:
            source_version = _active_version_index(message)
            source_model = _version_model(message, source_version)
            source_created_at = message.created_at
        now = utcnow()
        favorite = UserFavorite(
            user_id=user_id,
            session_id=session_id,
            message_id=message_id,
            title=title,
            question=question or None,
            content=content,
            excerpt=excerpt or None,
            tags=tags,
            device_model=device_model or None,
            fault_code=fault_code or None,
            note=note or None,
            source_model=source_model,
            source_version=source_version,
            source_created_at=source_created_at,
            created_at=now,
            updated_at=now,
        )
        try:
            self.db.add(favorite)
            self._commit()
            self.db.refresh(favorite)
        except Exception:
            self._rollback_quietly()
            raise
        return self._favorite_dict(favorite)

    def get_favorite(self, favorite_id: int, user_id: int) -> Dict[str, Any]:
        return self._favorite_dict(self._get_favorite(favorite_id, user_id))

    def get_favorite_citation(
        self, favorite_id: int, user_id: int, version: Optional[str] = "snapshot"
    ) -> Dict[str, Any]:
        """供“引用收藏”使用：默认返回收藏时的快照，显式选择 latest 时回读原消息最新版。"""

        # 先做归属校验：他人的收藏在任何参数下都按不存在处理。
        favorite = self._get_favorite(favorite_id, user_id)
        if version is None or (isinstance(version, str) and not version.strip()):
            selected = "snapshot"
        elif isinstance(version, str) and version.strip() in ("snapshot", "latest"):
            selected = version.strip()
        else:
            raise WorkspaceValidationError("version 仅支持 snapshot（默认）或 latest")

        state = self._original_version_state(favorite)
        if selected == "snapshot":
            content = favorite.content
            model = favorite.source_model
            version_index = favorite.source_version
        else:
            message = self._resolve_original_message(favorite)
            if message is None:
                raise WorkspaceNotFound("原消息不存在或已删除，无法引用最新版本")
            version_index = _latest_version_index(message)
            content = _version_content(message, version_index)
            model = _version_model(message, version_index)
        return {
            "favorite_id": favorite.id,
            "title": favorite.title,
            "question": favorite.question,
            "device_model": favorite.device_model,
            "fault_code": favorite.fault_code,
            "tags": _favorite_tags(favorite.tags),
            "content": content,
            "excerpt": favorite.excerpt,
            "model": model,
            "version": selected,
            "version_index": version_index,
            "source_model": favorite.source_model,
            "source_version": favorite.source_version,
            "source_created_at": _iso(favorite.source_created_at),
            "latest_version": state["latest_version"],
            "latest_model": state["latest_model"],
            "has_newer_version": state["has_newer_version"],
            "original_available": state["original_available"],
        }

    def update_favorite(
        self, favorite_id: int, user_id: int, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        favorite = self._get_favorite(favorite_id, user_id)
        allowed = {
            "title",
            "content",
            "excerpt",
            "tags",
            "device_model",
            "fault_code",
            "note",
            "question",
        }
        # 先完整校验，再统一赋值，避免部分更新后校验失败留下脏状态。
        new_title = favorite.title
        new_content = favorite.content
        new_excerpt = favorite.excerpt
        new_tags = _favorite_tags(favorite.tags)
        new_device = favorite.device_model
        new_fault = favorite.fault_code
        new_note = favorite.note
        new_question = favorite.question

        if "title" in body:
            title_raw = body.get("title")
            if title_raw is not None and not isinstance(title_raw, str):
                raise WorkspaceValidationError("title 必须为字符串")
            new_title = (title_raw or "").strip()
            if len(new_title) > FAVORITE_TITLE_MAX:
                raise WorkspaceValidationError(
                    f"title 长度不能超过{FAVORITE_TITLE_MAX}个字符"
                )
        if "content" in body:
            content_raw = body.get("content")
            if content_raw is not None and not isinstance(content_raw, str):
                raise WorkspaceValidationError("content 必须为字符串")
            new_content = (content_raw or "").strip()
        if "excerpt" in body:
            new_excerpt = _require_text(
                body.get("excerpt"), "excerpt", allow_empty=True
            )
        if "tags" in body:
            new_tags = _normalize_tags(body.get("tags"))
        if "device_model" in body:
            new_device = _require_text(
                body.get("device_model"),
                "device_model",
                max_len=FAVORITE_DEVICE_MAX,
                allow_empty=True,
            )
        if "fault_code" in body:
            new_fault = _require_text(
                body.get("fault_code"),
                "fault_code",
                max_len=FAVORITE_FAULT_MAX,
                allow_empty=True,
            )
        if "note" in body:
            new_note = _require_text(body.get("note"), "note", allow_empty=True)
        if "question" in body:
            new_question = _require_text(
                body.get("question"), "question", allow_empty=True
            )

        if not (new_content or "").strip() and not (new_excerpt or "").strip():
            raise WorkspaceValidationError("收藏内容或摘要不能为空")
        if not (new_content or "").strip():
            new_content = (new_excerpt or "").strip()
        if not (new_title or "").strip():
            new_title = new_content[:30]

        if not any(key in body for key in allowed):
            return self._favorite_dict(favorite)

        favorite.title = new_title
        favorite.content = new_content
        favorite.excerpt = new_excerpt or None
        favorite.tags = new_tags
        favorite.device_model = new_device or None
        favorite.fault_code = new_fault or None
        favorite.note = new_note or None
        favorite.question = new_question or None
        favorite.updated_at = utcnow()
        try:
            self._commit()
            self.db.refresh(favorite)
        except Exception:
            self._rollback_quietly()
            raise
        return self._favorite_dict(favorite)

    def delete_favorite(self, favorite_id: int, user_id: int) -> None:
        favorite = self._get_favorite(favorite_id, user_id)
        try:
            self.db.delete(favorite)
            self._commit()
        except Exception:
            self._rollback_quietly()
            raise

    # ---- 诊断任务中心 ----

    def _get_task(self, task_id: int, user_id: int) -> DiagnosticTask:
        task = (
            self.db.query(DiagnosticTask)
            .filter(DiagnosticTask.id == task_id, DiagnosticTask.user_id == user_id)
            .first()
        )
        if task is None:
            raise WorkspaceNotFound("诊断任务不存在")
        return task

    @staticmethod
    def _task_dict(task: DiagnosticTask) -> Dict[str, Any]:
        return {
            "id": task.id,
            "session_id": task.session_id,
            "message_id": task.message_id,
            "title": task.title,
            "kind": task.kind,
            "status": task.status,
            "progress": task.progress if task.progress is not None else 0,
            "stage": task.stage,
            "error_message": task.error_message,
            "result_summary": task.result_summary,
            "is_read": bool(task.is_read),
            "created_at": _iso(task.created_at),
            "updated_at": _iso(task.updated_at),
            "completed_at": _iso(task.completed_at),
        }

    def list_tasks(
        self,
        user_id: int,
        *,
        status: Optional[str] = None,
        unread: Optional[bool] = None,
        limit: int = 100,
        offset: int = 0,
        page: Optional[int] = None,
        page_size: Optional[int] = None,
    ) -> Dict[str, Any]:
        offset_value, limit_value, page_value, page_size_value, with_page_meta = _resolve_list_window(
            limit, offset, page, page_size, default_limit=100,
        )
        base_query = self.db.query(DiagnosticTask).filter(DiagnosticTask.user_id == user_id)
        # 未读数是当前用户全部任务的角标，不随列表的状态/已读筛选变化。
        unread_count = base_query.filter(DiagnosticTask.is_read.is_(False)).count()
        query = base_query
        status_filter = (status or "").strip()
        if status_filter:
            if status_filter not in TASK_STATUSES:
                raise WorkspaceValidationError(
                    "无效的任务状态，仅支持：" + "、".join(TASK_STATUSES)
                )
            query = query.filter(DiagnosticTask.status == status_filter)
        if unread is True:
            query = query.filter(DiagnosticTask.is_read.is_(False))
        elif unread is False:
            query = query.filter(DiagnosticTask.is_read.is_(True))
        total = query.count()
        rows = (
            query.order_by(DiagnosticTask.updated_at.desc(), DiagnosticTask.id.desc())
            .offset(offset_value)
            .limit(limit_value)
            .all()
        )
        result: Dict[str, Any] = {
            "items": [self._task_dict(t) for t in rows],
            "total": total,
            "unread_count": unread_count,
        }
        if with_page_meta:
            result.update({
                "page": page_value,
                "page_size": page_size_value,
                "has_more": offset_value + len(rows) < total,
            })
        return result

    def create_task(self, user_id: int, body: Dict[str, Any]) -> Dict[str, Any]:
        session_id = _optional_positive_int(body.get("session_id"), "session_id")
        message_id = _optional_positive_int(body.get("message_id"), "message_id")
        # 引用其他用户的会话/消息时优先按资源不存在处理；再做其余字段校验。
        self._validate_message_links(user_id, session_id, message_id)
        title = _require_text(body.get("title"), "任务标题", required=True, max_len=TASK_TITLE_MAX)
        kind_raw = body.get("kind", "chat")
        if kind_raw is None or (isinstance(kind_raw, str) and not kind_raw.strip()):
            kind = "chat"
        elif not isinstance(kind_raw, str):
            raise WorkspaceValidationError("kind 必须为字符串")
        else:
            kind = kind_raw.strip()
            if len(kind) > TASK_KIND_MAX:
                raise WorkspaceValidationError(
                    f"kind 长度不能超过{TASK_KIND_MAX}个字符"
                )
        status_raw = body.get("status", "queued")
        status = "queued" if status_raw is None else status_raw
        if not isinstance(status, str) or status not in TASK_STATUSES:
            raise WorkspaceValidationError(
                "无效的任务状态，仅支持：" + "、".join(TASK_STATUSES)
            )
        progress = _progress_field(0 if body.get("progress") is None else body.get("progress"))
        stage = _require_text(
            body.get("stage"), "stage", max_len=TASK_STAGE_MAX, allow_empty=True
        )
        result_summary = _require_text(
            body.get("result_summary"), "result_summary", allow_empty=True
        )
        now = utcnow()
        task = DiagnosticTask(
            user_id=user_id,
            session_id=session_id,
            message_id=message_id,
            title=title,
            kind=kind,
            status=status,
            progress=progress,
            stage=stage or None,
            error_message=None,
            result_summary=result_summary or None,
            is_read=False,
            created_at=now,
            updated_at=now,
            completed_at=now if status == "completed" else None,
        )
        try:
            self.db.add(task)
            self._commit()
            self.db.refresh(task)
        except Exception:
            self._rollback_quietly()
            raise
        return self._task_dict(task)

    def get_task(self, task_id: int, user_id: int) -> Dict[str, Any]:
        return self._task_dict(self._get_task(task_id, user_id))

    def update_task(
        self, task_id: int, user_id: int, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        task = self._get_task(task_id, user_id)
        now = utcnow()
        old_status = task.status

        # 校验阶段：先完成所有字段校验/归属校验，再修改 ORM 对象。
        new_title = task.title
        new_status = task.status
        new_progress = task.progress
        new_stage = task.stage
        new_error = task.error_message
        new_result = task.result_summary
        new_is_read = bool(task.is_read)
        new_session_id = task.session_id
        new_message_id = task.message_id

        if "title" in body:
            new_title = _require_text(
                body.get("title"), "任务标题", required=True, max_len=TASK_TITLE_MAX
            ) or ""
        if "status" in body:
            status_raw = body.get("status")
            if not isinstance(status_raw, str) or status_raw not in TASK_PATCH_STATUSES:
                raise WorkspaceValidationError(
                    "无效的任务状态，仅支持：" + "、".join(TASK_PATCH_STATUSES)
                )
            new_status = status_raw
        if "progress" in body:
            new_progress = _progress_field(body.get("progress"))
        if "stage" in body:
            new_stage = _require_text(
                body.get("stage"), "stage", max_len=TASK_STAGE_MAX, allow_empty=True
            )
        if "error_message" in body:
            new_error = _require_text(
                body.get("error_message"), "error_message", allow_empty=True
            )
        if "result_summary" in body:
            new_result = _require_text(
                body.get("result_summary"), "result_summary", allow_empty=True
            )
        if "is_read" in body:
            new_is_read = _bool_field(body.get("is_read"), "is_read")
        if "session_id" in body:
            new_session_id = _optional_positive_int(body.get("session_id"), "session_id")
        if "message_id" in body:
            new_message_id = _optional_positive_int(body.get("message_id"), "message_id")
        if "session_id" in body or "message_id" in body:
            self._validate_message_links(user_id, new_session_id, new_message_id)

        task.title = new_title
        task.status = new_status
        task.progress = new_progress
        task.stage = new_stage or None
        task.error_message = new_error or None
        task.result_summary = new_result or None
        task.is_read = new_is_read
        task.session_id = new_session_id
        task.message_id = new_message_id
        if "status" in body:
            if new_status == "completed":
                # 已完成任务的其它字段更新（或重复标记 completed）保留首次完成时间。
                if old_status != "completed" or task.completed_at is None:
                    task.completed_at = now
            elif old_status == "completed":
                task.completed_at = None
        task.updated_at = now
        try:
            self._commit()
            self.db.refresh(task)
        except Exception:
            self._rollback_quietly()
            raise
        return self._task_dict(task)

    def retry_task(self, task_id: int, user_id: int) -> Dict[str, Any]:
        task = self._get_task(task_id, user_id)
        if task.status not in ("failed", "cancelled"):
            raise WorkspaceConflict("仅失败或已取消的任务可以重试")
        now = utcnow()
        task.status = "queued"
        task.progress = 0
        task.stage = None
        task.error_message = None
        task.result_summary = None
        task.is_read = False
        task.completed_at = None
        task.updated_at = now
        try:
            self._commit()
            self.db.refresh(task)
        except Exception:
            self._rollback_quietly()
            raise
        return self._task_dict(task)

    def cancel_task(self, task_id: int, user_id: int) -> Dict[str, Any]:
        task = self._get_task(task_id, user_id)
        if task.status not in ("queued", "running"):
            raise WorkspaceConflict("仅排队中或运行中的任务可以取消")
        task.status = "cancelled"
        task.updated_at = utcnow()
        try:
            self._commit()
            self.db.refresh(task)
        except Exception:
            self._rollback_quietly()
            raise
        return self._task_dict(task)

    def delete_task(self, task_id: int, user_id: int) -> None:
        task = self._get_task(task_id, user_id)
        try:
            self.db.delete(task)
            self._commit()
        except Exception:
            self._rollback_quietly()
            raise

    # ---- 长回答结论卡 ----

    def _shape_conclusion(self, data: Any, message_id: int) -> Optional[Dict[str, Any]]:
        if not isinstance(data, dict):
            return None
        if "summary" not in data or "likely_cause" not in data:
            return None
        completeness = _resolve_completeness_level(data)
        basis = data.get("completeness_basis")
        if not isinstance(basis, str) or not basis.strip():
            basis = _COMPLETENESS_FALLBACK_BASIS[completeness]
        evidence = data.get("evidence_needed")
        steps = data.get("next_steps")
        if not isinstance(evidence, list):
            evidence = []
        if not isinstance(steps, list):
            steps = []
        generated_at = data.get("generated_at")
        if not isinstance(generated_at, str) or not generated_at:
            generated_at = _iso(utcnow())
        return {
            "message_id": int(message_id),
            "summary": _clip(data.get("summary"), 120),
            "likely_cause": _clip(data.get("likely_cause"), 120),
            "completeness_level": completeness,
            "completeness_label": _completeness_label(completeness),
            "completeness_basis": _clip(basis.strip(), 160),
            "evidence_needed": [_clip(x, 160) for x in evidence[:3]],
            "next_steps": [_clip(x, 160) for x in steps[:3]],
            "generated_at": generated_at,
            "extraction_mode": EXTRACTION_MODE,
            "extraction_notice": EXTRACTION_NOTICE,
        }

    def _find_insight(
        self, session_id: int, message_id: int, user_id: int
    ) -> Optional[MessageInsight]:
        insight = (
            self.db.query(MessageInsight)
            .filter(MessageInsight.message_id == message_id)
            .first()
        )
        if insight is None:
            return None
        # 正常写入时三者一致；若存在脏数据/跨用户记录，不返回、也不复用它。
        if insight.user_id != user_id or insight.session_id != session_id:
            return None
        return insight

    def _generate_and_persist_conclusion(
        self,
        *,
        session_id: int,
        message_id: int,
        user_id: int,
        content: str,
        regenerate: bool,
    ) -> Dict[str, Any]:
        payload = generate_conclusion(content, message_id=message_id)
        insight = self._find_insight(session_id, message_id, user_id)
        if insight is None:
            # 同 message_id 可能被其他用户脏数据占用；优先正常新增，冲突时尝试回读。
            existing_any = (
                self.db.query(MessageInsight)
                .filter(MessageInsight.message_id == message_id)
                .first()
            )
            if existing_any is not None:
                # 非当前用户所有的异常行：不覆盖他人数据，也不泄露其内容。
                raise WorkspaceConflict("该消息的结论缓存已被占用，无法写入")
            insight = MessageInsight(
                user_id=user_id,
                session_id=session_id,
                message_id=message_id,
                conclusion=payload,
            )
            self.db.add(insight)
        else:
            insight.conclusion = payload
            insight.updated_at = utcnow()
        try:
            self._commit()
            self.db.refresh(insight)
        except IntegrityError:
            self._rollback_quietly()
            existing = self._find_insight(session_id, message_id, user_id)
            if existing is not None and not regenerate:
                shaped = self._shape_conclusion(existing.conclusion, message_id)
                if shaped is not None:
                    return shaped
            raise
        except Exception:
            self._rollback_quietly()
            raise
        shaped = self._shape_conclusion(insight.conclusion, message_id)
        if shaped is None:
            return payload
        return shaped

    def get_conclusion(
        self, session_id: int, message_id: int, user_id: int
    ) -> Dict[str, Any]:
        message = self._get_owned_assistant_ready(session_id, message_id, user_id)
        insight = self._find_insight(session_id, message_id, user_id)
        if insight is not None:
            shaped = self._shape_conclusion(insight.conclusion, message_id)
            if shaped is not None:
                return shaped
        return self._generate_and_persist_conclusion(
            session_id=session_id,
            message_id=message_id,
            user_id=user_id,
            content=str(message.content),
            regenerate=False,
        )

    def regenerate_conclusion(
        self, session_id: int, message_id: int, user_id: int
    ) -> Dict[str, Any]:
        message = self._get_owned_assistant_ready(session_id, message_id, user_id)
        return self._generate_and_persist_conclusion(
            session_id=session_id,
            message_id=message_id,
            user_id=user_id,
            content=str(message.content),
            regenerate=True,
        )

    # ---- 回答后快捷动作（只读，不落库） ----

    def quick_action(
        self,
        session_id: int,
        message_id: int,
        user_id: int,
        action: str,
        question: Optional[str] = None,
    ) -> Dict[str, Any]:
        # 先校验资源归属，确保访问他人/不存在的消息时始终是 404。
        message = self._get_owned_assistant_ready(session_id, message_id, user_id)
        if not isinstance(action, str) or not action.strip():
            raise WorkspaceValidationError(
                "action 参数必填，仅支持：" + "、".join(ACTION_TYPES)
            )
        action_key = action.strip()
        if action_key not in ACTION_TYPES:
            raise WorkspaceValidationError(
                "不支持的快捷动作，仅支持：" + "、".join(ACTION_TYPES)
            )
        if question is not None and not isinstance(question, str):
            raise WorkspaceValidationError("question 必须为字符串")
        insight = self._find_insight(session_id, message_id, user_id)
        conclusion: Optional[Dict[str, Any]] = None
        if insight is not None:
            conclusion = self._shape_conclusion(insight.conclusion, message_id)
        if conclusion is None:
            conclusion = generate_conclusion(str(message.content), message_id=message_id)
        # 只读：不 add、不 commit、不写 MessageInsight，也不修改 message。
        return build_quick_action(
            action_key,
            conclusion,
            question=question.strip() if isinstance(question, str) and question.strip() else None,
        )

    # ---- 证据抽屉 ----

    def get_evidence(
        self, session_id: int, message_id: int, user_id: int
    ) -> Dict[str, Any]:
        session, message = self._get_owned_message(session_id, message_id, user_id)
        items: List[Dict[str, Any]] = []

        # 1) 知识库引用证据
        sources = message.sources if isinstance(message.sources, list) else []
        for source in sources:
            if not isinstance(source, dict):
                continue
            raw_doc_id = source.get("id") or source.get("doc_id")
            doc_id: Optional[int] = None
            if isinstance(raw_doc_id, bool):
                doc_id = None
            elif isinstance(raw_doc_id, int):
                doc_id = raw_doc_id
            elif isinstance(raw_doc_id, str) and raw_doc_id.strip().isdigit():
                doc_id = int(raw_doc_id.strip())
            doc: Optional[KnowledgeDocument] = None
            if doc_id is not None:
                doc = (
                    self.db.query(KnowledgeDocument)
                    .filter(KnowledgeDocument.id == doc_id)
                    .first()
                )
            available = doc is not None

            title = source.get("title") or "未命名知识"
            section = source.get("section") or ""
            section_content = ""
            if doc is not None:
                section_obj: Optional[KnowledgeSection] = None
                section_key = source.get("section_key")
                if isinstance(section_key, str) and section_key.strip():
                    section_obj = (
                        self.db.query(KnowledgeSection)
                        .filter(
                            KnowledgeSection.doc_id == doc.id,
                            KnowledgeSection.section_key == section_key.strip(),
                        )
                        .first()
                    )
                if section_obj is None:
                    candidate_titles = []
                    for key in ("section", "section_title", "title"):
                        value = source.get(key)
                        if isinstance(value, str) and value.strip():
                            candidate_titles.append(value.strip())
                    for candidate in candidate_titles:
                        section_obj = (
                            self.db.query(KnowledgeSection)
                            .filter(
                                KnowledgeSection.doc_id == doc.id,
                                KnowledgeSection.title == candidate,
                            )
                            .first()
                        )
                        if section_obj is not None:
                            break
                if section_obj is not None and (section_obj.content or "").strip():
                    section_content = section_obj.content or ""
                else:
                    section_content = (doc.content or "")[:600]

            excerpt = source.get("excerpt")
            if not isinstance(excerpt, str) or not excerpt.strip():
                excerpt = section_content[:600]
            raw_images = source.get("images") if isinstance(source.get("images"), list) else []
            images: List[Dict[str, Any]] = []
            for image in raw_images:
                if isinstance(image, dict) and image.get("id") is not None:
                    images.append(
                        {
                            "id": image.get("id"),
                            "url": f"/api/v1/knowledge/images/{image.get('id')}",
                        }
                    )
                elif isinstance(image, int) and not isinstance(image, bool):
                    images.append(
                        {"id": image, "url": f"/api/v1/knowledge/images/{image}"}
                    )
            items.append(
                {
                    "kind": "knowledge",
                    "doc_id": doc_id,
                    "num": source.get("num"),
                    "title": title,
                    "section": section,
                    "excerpt": excerpt,
                    "section_content": section_content,
                    "available": available,
                    "relation": "支持回答中的引用结论",
                    "tips": "" if available else "引用已失效，请重新检索",
                    "images": images,
                }
            )

        # 2) 现场截图证据
        image_ids = message.image_ids if isinstance(message.image_ids, list) else []
        valid_image_ids: List[int] = []
        for raw_id in image_ids:
            if isinstance(raw_id, int) and not isinstance(raw_id, bool):
                valid_image_ids.append(raw_id)
            elif isinstance(raw_id, str) and raw_id.strip().isdigit():
                valid_image_ids.append(int(raw_id.strip()))
        if valid_image_ids:
            image_rows = (
                self.db.query(ChatImageUpload)
                .filter(
                    ChatImageUpload.id.in_(valid_image_ids),
                    ChatImageUpload.session_id == session_id,
                    or_(
                        ChatImageUpload.user_id == user_id,
                        ChatImageUpload.user_id.is_(None),
                    ),
                )
                .all()
            )
            by_id = {row.id: row for row in image_rows}
            for img_id in valid_image_ids:
                image = by_id.get(img_id)
                if image is None:
                    continue
                filename = image.filename or "现场截图"
                excerpt = (image.extracted_text or "")[:600]
                available = image.status == "succeeded"
                if available and excerpt:
                    tips = ""
                elif image.status == "failed":
                    tips = "截图识别失败，请重新上传或检查原图"
                elif not available and image.status in ("pending", "recognizing"):
                    tips = "截图仍在识别中，请稍后刷新"
                else:
                    tips = "截图未识别到可用文字，可点击查看原图"
                items.append(
                    {
                        "kind": "image",
                        "title": filename,
                        "filename": filename,
                        "excerpt": excerpt,
                        "available": available,
                        "relation": "现场截图识别证据",
                        "tips": tips,
                    }
                )

        # 3) 上传日志诊断证据
        log_id = message.log_id if message.log_id is not None else session.log_id
        if log_id is not None:
            log = self.db.query(Log).filter(Log.id == log_id).first()
            if log is not None:
                attached_to_session = session.log_id == log.id
                owned = log.upload_user_id == user_id or attached_to_session
                if owned:
                    analysis = (
                        self.db.query(Analysis)
                        .filter(Analysis.log_id == log.id)
                        .order_by(Analysis.created_at.desc(), Analysis.id.desc())
                        .first()
                    )
                    excerpt_text = ""
                    if analysis is not None:
                        for field in ("root_cause", "summary", "user_query"):
                            value = getattr(analysis, field, None)
                            if isinstance(value, str) and value.strip():
                                excerpt_text = value
                                break
                    items.append(
                        {
                            "kind": "log",
                            "title": "上传日志：" + (log.filename or "未命名日志"),
                            "excerpt": excerpt_text[:600],
                            "available": True,
                            "relation": "上传日志诊断证据",
                        }
                    )

        return {"message_id": message_id, "items": items}
