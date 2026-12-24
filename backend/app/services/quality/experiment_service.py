"""模型/版本对比实验服务。

职责：
  - 创建实验时固化样本选择（approved GoldenSample）与变体清单；
  - 同步执行所有变体：逐样本调用 Provider.chat，记录延迟、token 估算、
    相似度、通过情况与错误；
  - 产出每条变体的 metrics/results 以及实验级 recommendation。

口径：
  - 通过：expected_answer 非空，且归一化后的实际回答包含标准答案（normalized）
    或 SequenceMatcher 相似度 >= SIMILARITY_THRESHOLD；
  - expected_answer 为空：只记相似度 0.0 / passed=None，计 completed 但不计
    passed/failed，不拉低 pass_rate；
  - 单样本异常：记 error、error_count+1，继续跑后续样本；
  - 变体至少有一个样本成功即 completed，否则 failed；
  - 实验任一 mandatory 变体 completed 即 completed，全部 failed 才 failed。
"""

from __future__ import annotations

import json
import math
import re
import time
import unicodedata
import zlib
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.models import (
    GoldenSample,
    ModelExperiment,
    ModelExperimentVariant,
    ModelRoutingAdoption,
)

# 评判口径：低于该相似度且不包含标准答案即判失败。
SIMILARITY_THRESHOLD = 0.35
MAX_VARIANTS = 5
MIN_VARIANTS = 1
DEFAULT_SAMPLE_COUNT = 5
MAX_SAMPLE_COUNT = 20
MAX_ACTUAL_ANSWER_CHARS = 8000
MAX_ERROR_CHARS = 500
MAX_NAME_CHARS = 160
MAX_LABEL_CHARS = 120
MAX_MODEL_CHARS = 120
MAX_PROVIDER_CHARS = 64
MAX_PROMPT_VERSION_CHARS = 64

EXPERIMENT_SCENES: Tuple[str, ...] = ("log_diagnosis", "screenshot_ocr", "knowledge_qa")
SCENE_LABELS: Dict[str, str] = {
    "log_diagnosis": "日志诊断",
    "screenshot_ocr": "截图识别",
    "knowledge_qa": "知识问答",
}
DEFAULT_SCENE = "knowledge_qa"
DEFAULT_MIN_PASS_RATE = 0.80
DEFAULT_MAX_FAILURE_RATE = 0.20
TRAFFIC_INTEGRATION = "routing_resolver"
TRAFFIC_ENV_SWITCH = "EXPERIMENT_TRAFFIC_ENABLED"
TRAFFIC_DISABLED_MESSAGE = (
    "实验自动线上分流已关闭（EXPERIMENT_TRAFFIC_ENABLED=false），仅允许离线实验；"
    "显式开启环境开关后才能启用"
)
TRAFFIC_NOTE = (
    "实验提供 resolve_routed_model(db, scene, identity, default_model) 灰度解析函数；"
    "仅当环境开关 EXPERIMENT_TRAFFIC_ENABLED=true 且实验显式启用、门禁通过、到期时，"
    "才由调用方（如 ChatService）按 scene 与分桶结果决定是否命中候选模型；"
    "管理员显式采纳实验胜者的版本经 /adoptions 接口生效，采纳不会自动开启线上分流。"
)
ADOPTION_STATUSES: Tuple[str, ...] = ("active", "superseded", "rolled_back")
MAX_ADOPTION_NOTE_CHARS = 500

_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
_WHITESPACE_RE = re.compile(r"\s+")

PROMPT_PLACEHOLDER = "{question}"
DEFAULT_PROMPT_VERSION = "v1"
# prompt_version → 版本化模板文件。当前只提供 v1；未来新增模板时必须同时登记在此，
# 执行时会按 variant.prompt_version 真正选择对应模板，不能回显版本却仍跑默认模板。
EXPERIMENT_PROMPT_TEMPLATES: Dict[str, str] = {
    "v1": "model_experiment_v1.txt",
}
SUPPORTED_PROMPT_VERSIONS: Tuple[str, ...] = tuple(EXPERIMENT_PROMPT_TEMPLATES)
_EXPERIMENT_PROMPT_NAME = EXPERIMENT_PROMPT_TEMPLATES[DEFAULT_PROMPT_VERSION]


class ExperimentError(ValueError):
    """实验业务校验失败（映射为 HTTP 状态码）。"""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    """SQLite 取回的时间可能丢失 tzinfo，统一按 UTC 处理后再比较。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


# ---------------------------------------------------------------------------
# Provider / 提示词
# ---------------------------------------------------------------------------


def _canonical_provider_name(provider: Any) -> str:
    """把后台/前端常见的 provider 写法归一为 ProviderRegistry 的 canonical 键。"""
    key = str(provider or "").strip().lower().replace("-", "_")
    # 后台模型配置把 openai 作为 OpenAI 兼容适配器的别名。
    if key == "openai":
        return "openai_compatible"
    return key


def get_provider(provider: Optional[str] = None, *, model: Optional[str] = None):
    """解析实验变体实际应使用的 LLM Provider。

    旧的单参数调用 ``get_provider("deepseek")`` 保持 ProviderRegistry 的既有语义，
    但实验执行必须显式传 ``model=variant.model``：ProviderRegistry.get_provider()
    遇到 canonical provider 名（如 ``"deepseek"`` / ``"openai_compatible"``）只会
    用默认模型实例化，会忽略变体指定的模型。这里显式选择适配器，并把变体的
    ``model`` 透传给适配器；仅当后台模型配置属于同一 provider 时才复用它的
    api_key/base_url，避免把另一家的凭据带给不匹配的适配器。

    放在模块级而不是 Service 方法里，是为了测试可以
    ``monkeypatch.setattr(app.services.quality.experiment_service, "get_provider", fake)``。
    """
    from app.services.knowledge import provider_registry as registry_module

    registry = registry_module.ProviderRegistry()
    if model is None:
        # 向后兼容只传 provider/model 一个参数的调用。
        return registry.get_provider(provider)

    clean_model = str(model).strip()
    if not clean_model:
        raise ValueError("model 不能为空")
    if not str(provider or "").strip():
        # 未指定 provider：沿用模型名路由（后台模型配置 → 前缀规则）。
        return registry.get_provider(clean_model)

    canonical = _canonical_provider_name(provider)
    provider_cls = registry.providers.get(canonical)
    if provider_cls is None:
        supported = ", ".join(sorted(registry.providers))
        raise ValueError(f"不支持的 provider：{provider!r}（可选：{supported}）")

    model_cfg = registry_module._get_model_config(clean_model)
    if model_cfg is not None:
        cfg_provider = _canonical_provider_name(model_cfg.get("provider"))
        if cfg_provider and cfg_provider != canonical:
            # 模型配置属于另一个 provider：不复用其 api_key/base_url，但仍按调用方
            # 指定的 provider + model 调用对应的真实适配器。
            model_cfg = None
    provider_instance = registry._instantiate(
        provider_cls, model_cfg=model_cfg, model=clean_model,
    )
    return registry._finalize(provider_instance, clean_model)


def load_experiment_prompt_template(name: str = _EXPERIMENT_PROMPT_NAME) -> str:
    """读取版本化实验提示词模板（禁止把提示词硬编码在代码里）。"""
    path = _PROMPTS_DIR / name
    try:
        template = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ExperimentError(f"读取实验提示词模板失败: {name} ({exc})", status_code=500) from exc
    if PROMPT_PLACEHOLDER not in template:
        raise ExperimentError(f"实验提示词模板缺少 {PROMPT_PLACEHOLDER} 占位符: {name}", status_code=500)
    return template


def normalize_prompt_version(value: Any) -> str:
    """规范化实验提示词版本；当前只有 v1，其它版本一律拒绝。

    不能把 v2 等未提供的版本静默回退到 v1：那样详情/推荐里显示的是不同版本，
    实际执行的却是同一模板，对比结果没有意义。未来新增模板时在
    ``EXPERIMENT_PROMPT_TEMPLATES`` 登记后才会被接受。
    """
    cleaned = _clean_optional_str(value, "prompt_version", MAX_PROMPT_VERSION_CHARS)
    if cleaned is None:
        return DEFAULT_PROMPT_VERSION
    normalized = cleaned.lower()
    if normalized not in EXPERIMENT_PROMPT_TEMPLATES:
        supported = ", ".join(SUPPORTED_PROMPT_VERSIONS)
        raise ExperimentError(
            f"不支持的 prompt_version：{value!r}；当前仅提供模板版本 {supported}，"
            "不能对比未提供的提示词版本",
        )
    return normalized


def build_experiment_prompt(question: str, prompt_version: Any = DEFAULT_PROMPT_VERSION) -> str:
    """按版本读取真实模板，构造单轮 user 提问；绝不泄漏标准答案。"""
    version = normalize_prompt_version(prompt_version)
    template = load_experiment_prompt_template(EXPERIMENT_PROMPT_TEMPLATES[version])
    return template.replace(PROMPT_PLACEHOLDER, question or "")


# ---------------------------------------------------------------------------
# 文本处理 / 指标估算
# ---------------------------------------------------------------------------


def _normalize(text: Any) -> str:
    """归一化：NFKC + 小写 + 去掉全部空白，避免空格/大小写干扰匹配。"""
    if text is None:
        return ""
    value = unicodedata.normalize("NFKC", str(text))
    return _WHITESPACE_RE.sub("", value).lower()


def _stringify_answer(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)


def _format_error(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}".strip()
    if len(text) > MAX_ERROR_CHARS:
        text = text[:MAX_ERROR_CHARS]
    return text


def _clean_required_str(value: Any, field: str, max_chars: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ExperimentError(f"{field} 不能为空")
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise ExperimentError(f"{field} 长度不能超过 {max_chars} 个字符")
    return cleaned


def _clean_optional_str(value: Any, field: str, max_chars: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ExperimentError(f"{field} 必须是字符串")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_chars:
        raise ExperimentError(f"{field} 长度不能超过 {max_chars} 个字符")
    return cleaned


def _parse_datetime(value: Any, field: str) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z") or text.endswith("z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ExperimentError(f"{field} 必须是 ISO8601 时间字符串") from exc
    else:
        raise ExperimentError(f"{field} 必须是 ISO8601 时间字符串")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _as_rate(value: Any, field: str, default: Optional[float]) -> Optional[float]:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExperimentError(f"{field} 必须是 0~1 之间的数字")
    number = float(value)
    if not math.isfinite(number) or number < 0 or number > 1:
        raise ExperimentError(f"{field} 必须在 0~1 之间")
    return number


def _as_non_negative(value: Any, field: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExperimentError(f"{field} 必须是非负数字或 null")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ExperimentError(f"{field} 必须是非负数字或 null")
    return number


def _default_fallback() -> Dict[str, Any]:
    """默认回落目标（系统默认 Provider，仅作为建议，不执行流量切换）。"""
    try:
        from app.core.config import settings

        provider = settings.LLM_PROVIDER
    except Exception:  # noqa: BLE001 - 读取配置失败时仍返回可识别结构
        provider = None
    return {
        "to_default": True,
        "provider": provider,
        "model": None,
        "source": "settings.LLM_PROVIDER",
    }


def _traffic_globally_enabled() -> bool:
    """线上实验流量总开关：默认 false；仅显式环境开关开启才允许自动分流。"""
    try:
        from app.core.config import settings

        return bool(getattr(settings, "EXPERIMENT_TRAFFIC_ENABLED", False))
    except Exception:  # noqa: BLE001 - 配置读取失败按安全默认（关闭）处理
        return False


def _runtime_default_snapshot() -> Dict[str, Any]:
    """记录采纳发生时被替换的旧默认（仅配置指纹，不含 API Key 等密钥）。"""
    provider: Optional[str] = None
    model: Optional[str] = None
    source = "runtime"
    try:
        from app.core.config import settings

        provider = getattr(settings, "LLM_PROVIDER", None)
        model = provider
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.services.knowledge import provider_registry as registry_module

        cfg = registry_module._load_admin_config()
        llm = cfg.get("llm") if isinstance(cfg, dict) else None
        if isinstance(llm, dict):
            models = llm.get("models")
            if isinstance(models, list):
                chosen = next(
                    (
                        item for item in models
                        if isinstance(item, dict) and bool(item.get("isDefault"))
                    ),
                    next((item for item in models if isinstance(item, dict)), None),
                )
                if chosen is not None and str(chosen.get("model") or "").strip():
                    provider = chosen.get("provider") or provider
                    model = str(chosen.get("model")).strip()
                    source = "system_config.llm.models"
            elif str(llm.get("model") or "").strip():
                provider = llm.get("provider") or provider
                model = str(llm.get("model")).strip()
                source = "system_config.llm"
    except Exception:  # noqa: BLE001
        pass
    return {
        "kind": "baseline",
        "adoption_id": None,
        "provider": provider,
        "model": model,
        "scene": None,
        "source": source,
    }


def _traffic_state(experiment: Any) -> str:
    """灰度开关状态：disabled / blocked / scheduled / active。"""
    if not bool(experiment.traffic_enabled):
        return "disabled"
    if not _traffic_globally_enabled():
        return "blocked"
    if experiment.status != "completed" or experiment.gate_passed is not True:
        return "blocked"
    ratio = experiment.traffic_ratio
    if ratio is None or ratio <= 0:
        return "blocked"
    due = _as_utc(experiment.enabled_at)
    if due is None or due > _utcnow():
        return "scheduled"
    return "active"


def _traffic_blocked_reason(experiment: Any, state: Optional[str] = None) -> Optional[str]:
    """实验线上分流当前未生效的可展示原因；真正生效（active）时为 None。"""
    current = state if state is not None else _traffic_state(experiment)
    if current == "active":
        return None
    if not bool(experiment.traffic_enabled):
        if not _traffic_globally_enabled():
            return TRAFFIC_DISABLED_MESSAGE
        return "实验线上自动分流未启用（traffic_enabled=false）"
    if not _traffic_globally_enabled():
        return TRAFFIC_DISABLED_MESSAGE
    if experiment.status != "completed":
        return f"实验未完成（当前状态：{experiment.status}）"
    if experiment.gate_passed is not True:
        return (
            "门禁数据不足，禁止线上分流"
            if experiment.gate_passed is None else "门禁未通过，禁止线上分流"
        )
    if experiment.traffic_ratio is None or experiment.traffic_ratio <= 0:
        return "traffic_ratio=0，无线上流量"
    return "已启用但尚未到计划生效时间（enabled_at）"


class ExperimentService:
    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------
    # 创建
    # ------------------------------------------------------------------

    def create(
        self,
        *,
        name: Any,
        description: Any = None,
        models: Any = None,
        variants: Any = None,
        sample_ids: Any = None,
        sample_count: Any = None,
        prompt_version: Any = None,
        scene: Any = None,
        task_type: Any = None,
        traffic_ratio: Any = None,
        enabled_at: Any = None,
        baseline_pass_rate: Any = None,
        min_pass_rate: Any = None,
        max_failure_rate: Any = None,
        max_p95_latency_ms: Any = None,
        max_cost_per_sample: Any = None,
        gates: Any = None,
        created_by: Optional[int] = None,
    ) -> Dict[str, Any]:
        clean_name = _clean_required_str(name, "name", MAX_NAME_CHARS)
        if description is not None and not isinstance(description, str):
            raise ExperimentError("description 必须是字符串")
        clean_description = (description or "").strip() or None
        # 创建时即规范化并校验：未指定 → v1；不支持的版本直接 422，绝不静默执行 v1。
        base_prompt_version = normalize_prompt_version(prompt_version)
        clean_scene = self._clean_scene(scene if scene is not None else task_type)
        if traffic_ratio is None:
            clean_traffic_ratio = 100
        else:
            if isinstance(traffic_ratio, bool) or not isinstance(traffic_ratio, int):
                raise ExperimentError("traffic_ratio 必须是 0~100 的整数（百分比）")
            if traffic_ratio < 0 or traffic_ratio > 100:
                raise ExperimentError("traffic_ratio 必须在 0~100 之间")
            clean_traffic_ratio = traffic_ratio
        clean_enabled_at = _parse_datetime(enabled_at, "enabled_at")

        if gates is not None and not isinstance(gates, dict):
            raise ExperimentError("gates 必须是对象")
        gates_obj = gates or {}

        def _gate_value(key: str, top_value: Any) -> Any:
            # 顶层字段优先；未提供时回退到 gates 嵌套对象。
            return top_value if top_value is not None else gates_obj.get(key)

        clean_min_pass_rate = _as_rate(
            _gate_value("min_pass_rate", min_pass_rate), "min_pass_rate", DEFAULT_MIN_PASS_RATE,
        )
        clean_max_failure_rate = _as_rate(
            _gate_value("max_failure_rate", max_failure_rate),
            "max_failure_rate", DEFAULT_MAX_FAILURE_RATE,
        )
        clean_baseline = _as_rate(
            _gate_value("baseline_pass_rate", baseline_pass_rate), "baseline_pass_rate", None,
        )
        clean_max_p95 = _as_non_negative(
            _gate_value("max_p95_latency_ms", max_p95_latency_ms), "max_p95_latency_ms",
        )
        clean_max_cost = _as_non_negative(
            _gate_value("max_cost_per_sample", max_cost_per_sample), "max_cost_per_sample",
        )
        specs = self._normalize_variants(
            models=models, variants=variants, base_prompt_version=base_prompt_version,
        )
        selected = self._select_samples(sample_ids=sample_ids, sample_count=sample_count)

        gate_config = {
            "baseline_pass_rate": clean_baseline,
            "min_pass_rate": clean_min_pass_rate,
            "max_failure_rate": clean_max_failure_rate,
            "max_p95_latency_ms": clean_max_p95,
            "max_cost_per_sample": clean_max_cost,
        }
        variant_config = {
            "scene": clean_scene,
            "traffic_ratio": clean_traffic_ratio,
            "enabled_at": clean_enabled_at.isoformat() if clean_enabled_at else None,
            "gates": gate_config,
        }
        experiment = ModelExperiment(
            name=clean_name,
            description=clean_description,
            scene=clean_scene,
            sample_ids=[s.id for s in selected],
            status="pending",
            total_samples=len(selected),
            traffic_ratio=clean_traffic_ratio,
            baseline_pass_rate=clean_baseline,
            min_pass_rate=clean_min_pass_rate,
            max_failure_rate=clean_max_failure_rate,
            max_p95_latency_ms=clean_max_p95,
            max_cost_per_sample=clean_max_cost,
            gate_passed=None,
            gate_reason=None,
            traffic_enabled=False,
            enabled_at=clean_enabled_at,
            stopped_at=None,
            created_by=created_by,
            created_at=_utcnow(),
        )
        self.db.add(experiment)
        self.db.flush()
        for spec in specs:
            self.db.add(
                ModelExperimentVariant(
                    experiment_id=experiment.id,
                    label=spec["label"],
                    provider=spec["provider"],
                    model=spec["model"],
                    prompt_version=spec["prompt_version"],
                    status="pending",
                    completed_count=0,
                    passed_count=0,
                    failed_count=0,
                    error_count=0,
                    metrics={"config": dict(variant_config)},
                    results=[],
                )
            )
        self.db.commit()
        return self.get(experiment.id)

    @staticmethod
    def _clean_scene(value: Any) -> str:
        if value is None or value == "":
            return DEFAULT_SCENE
        if not isinstance(value, str) or value.strip() not in EXPERIMENT_SCENES:
            raise ExperimentError(
                f"无效的 scene/task_type：{value!r}（可选：{', '.join(EXPERIMENT_SCENES)}）"
            )
        return value.strip()

    def _normalize_variants(
        self, *, models: Any, variants: Any, base_prompt_version: Optional[str],
    ) -> List[Dict[str, Any]]:
        raw = variants if variants is not None else models
        if raw is None:
            raise ExperimentError("至少需要提供一个模型变体（models 或 variants）")
        if not isinstance(raw, list):
            raise ExperimentError("models/variants 必须是数组")
        if not raw:
            raise ExperimentError("至少需要提供一个模型变体")

        normalized: List[Dict[str, Any]] = []
        seen = set()
        for item in raw:
            if isinstance(item, str):
                spec: Dict[str, Any] = {"model": item}
            elif isinstance(item, dict):
                spec = item
            else:
                raise ExperimentError("变体必须是模型字符串或 {model, provider?, label?} 对象")

            model = _clean_required_str(spec.get("model"), "model", MAX_MODEL_CHARS)
            provider = _clean_optional_str(spec.get("provider"), "provider", MAX_PROVIDER_CHARS)
            label = _clean_optional_str(spec.get("label"), "label", MAX_LABEL_CHARS)
            raw_version = spec.get("prompt_version")
            prompt_version = normalize_prompt_version(
                raw_version if raw_version is not None else base_prompt_version,
            )

            # 去重：同 model + provider + prompt_version 只保留第一个。
            # 当前只有 v1 模板，不同 prompt_version 会在上面被拒绝；未来登记多个
            # 模板版本后，同模型不同版本才会成为可执行的对比变体。
            dedupe_key = (model, provider or "", prompt_version)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            normalized.append(
                {
                    "model": model,
                    "provider": provider,
                    "label": label or model,
                    "prompt_version": prompt_version,
                }
            )

        if len(normalized) > MAX_VARIANTS:
            raise ExperimentError(f"最多支持 {MAX_VARIANTS} 个对比变体（去重后 {len(normalized)} 个）")
        if len(normalized) < MIN_VARIANTS:
            raise ExperimentError("至少需要提供一个模型变体")
        return normalized

    def _select_samples(self, *, sample_ids: Any, sample_count: Any) -> List[GoldenSample]:
        if sample_ids is not None and not isinstance(sample_ids, list):
            raise ExperimentError("sample_ids 必须是整数数组")

        if sample_ids:
            ordered_ids: List[int] = []
            seen_ids = set()
            for raw_id in sample_ids:
                if isinstance(raw_id, bool) or not isinstance(raw_id, int):
                    raise ExperimentError("sample_ids 必须是整数数组")
                if raw_id <= 0:
                    raise ExperimentError("sample_ids 必须为正整数")
                if raw_id not in seen_ids:
                    seen_ids.add(raw_id)
                    ordered_ids.append(raw_id)
            if len(ordered_ids) > MAX_SAMPLE_COUNT:
                raise ExperimentError(f"单次实验最多选择 {MAX_SAMPLE_COUNT} 个样本")

            rows = (
                self.db.query(GoldenSample)
                .filter(GoldenSample.id.in_(ordered_ids))
                .all()
            )
            by_id = {row.id: row for row in rows}
            missing = [i for i in ordered_ids if i not in by_id]
            if missing:
                raise ExperimentError(f"样本不存在：{missing}")
            not_approved = [i for i in ordered_ids if by_id[i].status != "approved"]
            if not_approved:
                raise ExperimentError(f"仅支持使用已审核通过（approved）的样本，以下样本不可用：{not_approved}")
            return [by_id[i] for i in ordered_ids]

        if sample_count is None:
            count = DEFAULT_SAMPLE_COUNT
        else:
            if isinstance(sample_count, bool) or not isinstance(sample_count, int):
                raise ExperimentError("sample_count 必须是 1~20 的整数")
            if sample_count < 1 or sample_count > MAX_SAMPLE_COUNT:
                raise ExperimentError(f"sample_count 必须在 1~{MAX_SAMPLE_COUNT} 之间")
            count = sample_count

        rows = (
            self.db.query(GoldenSample)
            .filter(GoldenSample.status == "approved")
            .order_by(GoldenSample.id.asc())
            .limit(count)
            .all()
        )
        if not rows:
            raise ExperimentError("没有可用的已审核通过样本（approved）")
        return rows

    # ------------------------------------------------------------------
    # 查询 / 序列化
    # ------------------------------------------------------------------

    def list(self, *, status: Optional[str] = None) -> Dict[str, Any]:
        query = self.db.query(ModelExperiment)
        if status:
            query = query.filter(ModelExperiment.status == status)
        total = query.count()
        experiments = query.order_by(ModelExperiment.id.desc()).all()

        variant_map: Dict[int, List[ModelExperimentVariant]] = {}
        if experiments:
            exp_ids = [e.id for e in experiments]
            variants = (
                self.db.query(ModelExperimentVariant)
                .filter(ModelExperimentVariant.experiment_id.in_(exp_ids))
                .order_by(ModelExperimentVariant.id.asc())
                .all()
            )
            for variant in variants:
                variant_map.setdefault(variant.experiment_id, []).append(variant)

        return {
            "items": [
                self._serialize_experiment(
                    exp, variant_map.get(exp.id, []), include_results=False,
                )
                for exp in experiments
            ],
            "total": total,
        }

    def get(self, experiment_id: int, *, include_results: bool = True) -> Dict[str, Any]:
        experiment = self._get_row(experiment_id)
        variants = (
            self.db.query(ModelExperimentVariant)
            .filter(ModelExperimentVariant.experiment_id == experiment.id)
            .order_by(ModelExperimentVariant.id.asc())
            .all()
        )
        return self._serialize_experiment(experiment, variants, include_results=include_results)

    def _get_row(self, experiment_id: int) -> ModelExperiment:
        experiment = (
            self.db.query(ModelExperiment)
            .filter(ModelExperiment.id == experiment_id)
            .first()
        )
        if experiment is None:
            raise ExperimentError("实验不存在", status_code=404)
        return experiment

    def _serialize_experiment(
        self,
        experiment: ModelExperiment,
        variants: List[ModelExperimentVariant],
        *,
        include_results: bool,
    ) -> Dict[str, Any]:
        serialized_variants = [
            self._serialize_variant(v, include_results=include_results) for v in variants
        ]
        best = self._pick_best(variants)
        traffic_state = _traffic_state(experiment)
        return {
            "id": experiment.id,
            "name": experiment.name,
            "description": experiment.description,
            "scene": experiment.scene or DEFAULT_SCENE,
            "task_type": experiment.scene or DEFAULT_SCENE,
            "scene_label": SCENE_LABELS.get(experiment.scene or DEFAULT_SCENE, experiment.scene),
            "status": experiment.status,
            "sample_ids": list(experiment.sample_ids or []),
            "total_samples": experiment.total_samples,
            "traffic_ratio": experiment.traffic_ratio if experiment.traffic_ratio is not None else 100,
            "traffic_enabled": bool(experiment.traffic_enabled),
            "traffic_available": _traffic_globally_enabled(),
            "traffic_state": traffic_state,
            "traffic_effective": traffic_state == "active",
            "traffic_blocked_reason": _traffic_blocked_reason(experiment, traffic_state),
            "traffic_env_switch": TRAFFIC_ENV_SWITCH,
            "traffic_integration": TRAFFIC_INTEGRATION,
            "traffic_note": TRAFFIC_NOTE,
            "enabled_at": experiment.enabled_at,
            "stopped_at": experiment.stopped_at,
            "baseline_pass_rate": experiment.baseline_pass_rate,
            "min_pass_rate": (
                experiment.min_pass_rate
                if experiment.min_pass_rate is not None else DEFAULT_MIN_PASS_RATE
            ),
            "max_failure_rate": (
                experiment.max_failure_rate
                if experiment.max_failure_rate is not None else DEFAULT_MAX_FAILURE_RATE
            ),
            "max_p95_latency_ms": experiment.max_p95_latency_ms,
            "max_cost_per_sample": experiment.max_cost_per_sample,
            "gate_passed": experiment.gate_passed,
            "gate_reason": experiment.gate_reason,
            "gate_result": self._build_gate_result(experiment, best, serialized_variants),
            "created_by": experiment.created_by,
            "error_message": experiment.error_message,
            "created_at": experiment.created_at,
            "started_at": experiment.started_at,
            "finished_at": experiment.finished_at,
            "variants": serialized_variants,
            "recommendation": self._recommendation(variants),
        }

    @staticmethod
    def _serialize_variant(
        variant: ModelExperimentVariant, *, include_results: bool,
    ) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "id": variant.id,
            "experiment_id": variant.experiment_id,
            "label": variant.label,
            "provider": variant.provider,
            "model": variant.model,
            "prompt_version": variant.prompt_version,
            "status": variant.status,
            "completed_count": variant.completed_count or 0,
            "passed_count": variant.passed_count or 0,
            "failed_count": variant.failed_count or 0,
            "error_count": variant.error_count or 0,
            "avg_latency_ms": variant.avg_latency_ms,
            "total_tokens": variant.total_tokens,
            "estimated_cost": variant.estimated_cost,
            "metrics": variant.metrics or {},
            "error_message": variant.error_message,
            "started_at": variant.started_at,
            "finished_at": variant.finished_at,
        }
        if include_results:
            data["results"] = list(variant.results or [])
        return data

    @staticmethod
    def _pick_best(
        variants: List[ModelExperimentVariant],
    ) -> Optional[ModelExperimentVariant]:
        """评分最高的 completed 变体：pass_rate 高优先，其次 avg_latency_ms 低。"""
        completed = [v for v in variants if v.status == "completed"]
        if not completed:
            return None

        def _metrics(v: ModelExperimentVariant) -> Tuple[float, float, float]:
            metrics = v.metrics or {}
            try:
                pass_rate = float(metrics.get("pass_rate", 0.0) or 0.0)
            except (TypeError, ValueError):
                pass_rate = 0.0
            latency = v.avg_latency_ms
            if latency is None:
                latency = float("inf")
            try:
                similarity = float(metrics.get("avg_similarity", 0.0) or 0.0)
            except (TypeError, ValueError):
                similarity = 0.0
            return pass_rate, similarity, latency

        def _sort_key(v: ModelExperimentVariant):
            pass_rate, similarity, latency = _metrics(v)
            return (-pass_rate, latency, -similarity, v.id or 0)

        return min(completed, key=_sort_key)

    @staticmethod
    def _recommendation(
        variants: List[ModelExperimentVariant],
    ) -> Optional[Dict[str, Any]]:
        """推荐策略：completed 变体中 pass_rate 最高；并列取 avg_latency_ms 最低。"""
        best = ExperimentService._pick_best(variants)
        if best is None:
            return None
        metrics = best.metrics or {}
        try:
            pass_rate = float(metrics.get("pass_rate", 0.0) or 0.0)
        except (TypeError, ValueError):
            pass_rate = 0.0
        latency_value = best.avg_latency_ms if best.avg_latency_ms is not None else 0.0
        reason = (
            f"通过率最高（pass_rate={pass_rate:.4f}，effective_total="
            f"{metrics.get('effective_total', 0)}），"
            f"平均延迟 {float(latency_value):.2f} ms"
        )
        return {
            "variant_id": best.id,
            "model": best.model,
            "provider": best.provider,
            "label": best.label,
            "prompt_version": best.prompt_version,
            "pass_rate": pass_rate,
            "avg_latency_ms": best.avg_latency_ms,
            "reason": reason,
        }

    @staticmethod
    def _evaluate_checks(
        experiment: ModelExperiment, metrics: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """按门禁口径评估候选指标；缺数据记 insufficient_data（不算通过）。"""
        checks: List[Dict[str, Any]] = []

        def _number(key: str) -> Optional[float]:
            value = metrics.get(key)
            if value is None:
                return None
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        def _add(key: str, label: str, actual: Any, threshold: Any, op: str) -> None:
            if threshold is None:
                return
            if actual is None:
                status = "insufficient_data"
            elif op == ">=":
                status = "pass" if actual >= threshold else "fail"
            else:
                status = "pass" if actual <= threshold else "fail"
            checks.append(
                {
                    "key": key,
                    "label": label,
                    "actual": actual,
                    "threshold": threshold,
                    "op": op,
                    "status": status,
                }
            )

        pass_rate = _number("pass_rate")
        _add("min_pass_rate", "质量门禁（通过率）", pass_rate, experiment.min_pass_rate, ">=")
        _add(
            "baseline_pass_rate", "回归门禁（不低于基线）",
            pass_rate, experiment.baseline_pass_rate, ">=",
        )
        _add(
            "max_failure_rate", "失败率门禁",
            _number("failure_rate"), experiment.max_failure_rate, "<=",
        )
        _add(
            "max_p95_latency_ms", "P95 延迟门禁",
            _number("p95_latency_ms"), experiment.max_p95_latency_ms, "<=",
        )
        _add(
            "max_cost_per_sample", "单样本成本门禁",
            _number("cost_per_sample"), experiment.max_cost_per_sample, "<=",
        )
        return checks

    def _build_gate_result(
        self,
        experiment: ModelExperiment,
        best: Optional[ModelExperimentVariant],
        serialized_variants: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """详情中的门禁视图：优先读持久化结果，未运行则 not_run。"""
        if experiment.status in ("pending", "running"):
            return {
                "status": "not_run",
                "passed": None,
                "evaluated_variant_id": None,
                "model": None,
                "provider": None,
                "checks": [],
                "failed_checks": [],
                "passed_checks": [],
                "insufficient_checks": [],
                "fallback_to_default": False,
                "fallback": None,
                "recommended_action": "not_run",
                "traffic_applied": False,
                "reason": "实验尚未运行，门禁未评估",
            }
        metrics = (best.metrics or {}) if best is not None else {}
        checks = self._evaluate_checks(experiment, metrics) if best is not None else []
        passed = experiment.gate_passed
        if passed is True:
            status = "passed"
            action = "eligible_for_canary"
        elif passed is False:
            status = "failed"
            action = "fallback_to_default"
        else:
            status = "insufficient_data"
            action = "insufficient_data"
        failed_checks = [c for c in checks if c["status"] == "fail"]
        result: Dict[str, Any] = {
            "status": status,
            "passed": passed,
            "evaluated_variant_id": best.id if best is not None else None,
            "model": best.model if best is not None else None,
            "provider": best.provider if best is not None else None,
            "metrics": {
                "pass_rate": metrics.get("pass_rate"),
                "failure_rate": metrics.get("failure_rate"),
                "p95_latency_ms": metrics.get("p95_latency_ms"),
                "cost_per_sample": metrics.get("cost_per_sample"),
            },
            "checks": checks,
            "failed_checks": failed_checks,
            "passed_checks": [c for c in checks if c["status"] == "pass"],
            "insufficient_checks": [c for c in checks if c["status"] == "insufficient_data"],
            "fallback_to_default": passed is False,
            "fallback": _default_fallback() if passed is False else None,
            "recommended_action": action,
            "traffic_applied": _traffic_state(experiment) == "active",
            "reason": experiment.gate_reason,
            "variant_count": len(serialized_variants),
        }
        return result

    # ------------------------------------------------------------------
    # 删除
    # ------------------------------------------------------------------

    def delete(self, experiment_id: int) -> None:
        experiment = self._get_row(experiment_id)
        if experiment.status == "running":
            raise ExperimentError("运行中的实验不可删除", status_code=409)
        self.db.query(ModelExperimentVariant).filter(
            ModelExperimentVariant.experiment_id == experiment.id,
        ).delete(synchronize_session=False)
        self.db.delete(experiment)
        self.db.commit()

    # ------------------------------------------------------------------
    # 同步执行
    # ------------------------------------------------------------------

    def run(self, experiment_id: int) -> Dict[str, Any]:
        experiment = self._get_row(experiment_id)
        # 幂等：已完成的实验直接返回，不重复调用 Provider。
        if experiment.status == "completed":
            return self.get(experiment.id)

        variants = (
            self.db.query(ModelExperimentVariant)
            .filter(ModelExperimentVariant.experiment_id == experiment.id)
            .order_by(ModelExperimentVariant.id.asc())
            .all()
        )
        sample_ids = list(experiment.sample_ids or [])

        experiment.status = "running"
        experiment.started_at = _utcnow()
        experiment.finished_at = None
        experiment.error_message = None
        experiment.gate_passed = None
        experiment.gate_reason = None
        experiment.stopped_at = None
        self.db.commit()

        samples_by_id: Dict[int, GoldenSample] = {}
        if sample_ids:
            rows = (
                self.db.query(GoldenSample)
                .filter(GoldenSample.id.in_(sample_ids))
                .all()
            )
            samples_by_id = {row.id: row for row in rows}

        first_error: Optional[str] = None
        for variant in variants:
            self._run_variant(variant, sample_ids, samples_by_id)
            if first_error is None and variant.error_message:
                first_error = variant.error_message

        variants = (
            self.db.query(ModelExperimentVariant)
            .filter(ModelExperimentVariant.experiment_id == experiment.id)
            .all()
        )
        experiment = self._get_row(experiment_id)
        if any(v.status == "completed" for v in variants):
            experiment.status = "completed"
        else:
            experiment.status = "failed"
            if first_error is None:
                first_error = "所有变体均执行失败"
        gate_passed, gate_reason = self._apply_gate_result(experiment, variants)
        experiment.gate_passed = gate_passed
        experiment.gate_reason = gate_reason
        now = _utcnow()
        if gate_passed is not True:
            # 门禁失败或数据不足：自动关闭灰度并记录停用时间。
            experiment.traffic_enabled = False
            experiment.stopped_at = now
        elif not bool(experiment.traffic_enabled):
            experiment.stopped_at = None
        experiment.error_message = first_error
        experiment.finished_at = now
        self.db.commit()
        return self.get(experiment_id)

    def set_traffic(
        self,
        experiment_id: int,
        *,
        enabled: Any,
        enabled_at: Any = None,
    ) -> Dict[str, Any]:
        """启用/停用实验灰度。

        - enabled=True 仅允许 status=completed 且 gate_passed=True，否则 409。
        - enabled_at 可为计划生效时间（ISO8601）；未提供时保留尚未到期的计划时间，
          否则从当前时刻生效。未到 enabled_at 时 traffic_enabled 可为 True（计划已启用），
          但 traffic_effective=False，resolve_routed_model 也不会路由。
        - enabled=False 立即关闭并记录 stopped_at。
        """
        if not isinstance(enabled, bool):
            raise ExperimentError("enabled 必须是布尔值")
        experiment = self._get_row(experiment_id)
        now = _utcnow()
        if enabled:
            if not _traffic_globally_enabled():
                raise ExperimentError(TRAFFIC_DISABLED_MESSAGE, status_code=409)
            if experiment.status != "completed":
                raise ExperimentError(
                    f"仅已完成的实验允许启用流量（当前状态：{experiment.status}）", status_code=409,
                )
            if experiment.gate_passed is not True:
                reason = experiment.gate_reason or (
                    "门禁数据不足" if experiment.gate_passed is None else "门禁未通过"
                )
                raise ExperimentError(f"门禁未通过，禁止启用流量：{reason}", status_code=409)
            variants = (
                self.db.query(ModelExperimentVariant)
                .filter(ModelExperimentVariant.experiment_id == experiment.id)
                .all()
            )
            if self._pick_best(variants) is None:
                raise ExperimentError("没有可用的 completed 变体，禁止启用流量", status_code=409)
            explicit = _parse_datetime(enabled_at, "enabled_at") if enabled_at is not None else None
            current = _as_utc(experiment.enabled_at)
            if explicit is not None:
                new_enabled_at = explicit
            elif current is not None and current > now:
                new_enabled_at = current
            else:
                new_enabled_at = now
            experiment.traffic_enabled = True
            experiment.enabled_at = new_enabled_at
            experiment.stopped_at = None
        else:
            experiment.traffic_enabled = False
            experiment.stopped_at = now
        self.db.commit()
        return self.get(experiment.id)

    # ------------------------------------------------------------------
    # 实验胜者受控采纳为默认 / 回滚（版本化审计）
    # ------------------------------------------------------------------

    def _active_adoption_row(self) -> Optional[ModelRoutingAdoption]:
        return (
            self.db.query(ModelRoutingAdoption)
            .filter(ModelRoutingAdoption.status == "active")
            .order_by(ModelRoutingAdoption.id.desc())
            .first()
        )

    @staticmethod
    def _serialize_adoption(row: ModelRoutingAdoption) -> Dict[str, Any]:
        adopted_by = None
        if row.operator_id is not None or row.operator_name:
            adopted_by = {"id": row.operator_id, "username": row.operator_name}
        ended_by = None
        if row.ended_by_id is not None or row.ended_by_name:
            ended_by = {"id": row.ended_by_id, "username": row.ended_by_name}
        return {
            "adoption_id": row.id,
            "version": row.id,
            "experiment_id": row.experiment_id,
            "experiment_name": row.experiment_name,
            "variant_id": row.variant_id,
            "provider": row.provider,
            "model": row.model,
            "prompt_version": row.prompt_version,
            "scene": row.scene,
            "status": row.status,
            "adopted_at": row.adopted_at,
            "adopted_by": adopted_by,
            "note": row.note,
            "previous": row.previous or {},
            "snapshot": row.snapshot or {},
            "ended_at": row.ended_at,
            "ended_by": ended_by,
        }

    def _adoptable_items(self) -> List[Dict[str, Any]]:
        experiments = (
            self.db.query(ModelExperiment)
            .filter(
                ModelExperiment.status == "completed",
                ModelExperiment.gate_passed.is_(True),
            )
            .order_by(ModelExperiment.id.desc())
            .all()
        )
        active = self._active_adoption_row()
        items: List[Dict[str, Any]] = []
        for experiment in experiments:
            variants = (
                self.db.query(ModelExperimentVariant)
                .filter(ModelExperimentVariant.experiment_id == experiment.id)
                .order_by(ModelExperimentVariant.id.asc())
                .all()
            )
            best = self._pick_best(variants)
            if best is None or not str(best.model or "").strip():
                continue
            metrics = best.metrics or {}
            items.append(
                {
                    "experiment_id": experiment.id,
                    "name": experiment.name,
                    "scene": experiment.scene or DEFAULT_SCENE,
                    "variant_id": best.id,
                    "provider": best.provider,
                    "model": best.model,
                    "prompt_version": best.prompt_version or DEFAULT_PROMPT_VERSION,
                    "pass_rate": metrics.get("pass_rate"),
                    "avg_latency_ms": best.avg_latency_ms,
                    "is_active": bool(
                        active is not None
                        and active.experiment_id == experiment.id
                        and active.variant_id == best.id
                    ),
                }
            )
        return items

    def _rollback_view(self, active: Optional[ModelRoutingAdoption]) -> Dict[str, Any]:
        if active is None:
            return {"available": False, "target": None, "target_kind": None}
        if active.previous_adoption_id:
            prev = (
                self.db.query(ModelRoutingAdoption)
                .filter(ModelRoutingAdoption.id == active.previous_adoption_id)
                .first()
            )
            if prev is not None and prev.id != active.id:
                return {
                    "available": True,
                    "target": self._serialize_adoption(prev),
                    "target_kind": "adoption",
                }
        return {"available": True, "target": None, "target_kind": "baseline"}

    def get_adoption_state(self) -> Dict[str, Any]:
        """当前生效的默认采用版本、可采纳列表、回滚摘要与审计历史。"""
        active = self._active_adoption_row()
        history = (
            self.db.query(ModelRoutingAdoption)
            .order_by(ModelRoutingAdoption.id.desc())
            .all()
        )
        available = _traffic_globally_enabled()
        return {
            "active": self._serialize_adoption(active) if active is not None else None,
            "adoptable": self._adoptable_items(),
            "rollback": self._rollback_view(active),
            "history": [self._serialize_adoption(row) for row in history],
            "traffic": {
                "available": available,
                "env_switch": TRAFFIC_ENV_SWITCH,
                "reason": None if available else TRAFFIC_DISABLED_MESSAGE,
            },
        }

    def adopt(
        self,
        experiment_id: int,
        *,
        confirm: Any,
        variant_id: Any = None,
        note: Any = None,
        operator: Any = None,
        request: Any = None,
    ) -> Dict[str, Any]:
        """管理员显式采纳已完成且门禁通过的实验胜者为默认模型路由。

        - 必须 ``confirm is True``（严格布尔），否则 400；
        - 未完成 / 门禁未通过 / 无有效 completed 胜者 / variant_id 非胜者 → 409；
        - 同一实验+胜者已是 active → 幂等返回 unchanged=True；
        - 生成新版本并保留旧默认快照；旧的 active → superseded；
        - 仅写采纳版本，不修改实验 traffic_enabled，也不改写 system_config.json。
        """
        from app.services.system.audit_log import record_operation

        if confirm is not True:
            raise ExperimentError(
                "采纳必须显式确认：请求体需包含 confirm=true（布尔值）", status_code=400,
            )
        if note is not None:
            if not isinstance(note, str):
                raise ExperimentError("note 必须是字符串")
            note = note.strip() or None
            if note is not None and len(note) > MAX_ADOPTION_NOTE_CHARS:
                raise ExperimentError(f"note 长度不能超过 {MAX_ADOPTION_NOTE_CHARS} 个字符")
        if variant_id is not None and (
            isinstance(variant_id, bool) or not isinstance(variant_id, int)
        ):
            raise ExperimentError("variant_id 必须是整数")

        experiment = self._get_row(experiment_id)
        if experiment.status != "completed":
            raise ExperimentError(
                f"仅已完成的实验允许采纳为默认（当前状态：{experiment.status}）", status_code=409,
            )
        if experiment.gate_passed is not True:
            reason = experiment.gate_reason or (
                "门禁数据不足" if experiment.gate_passed is None else "门禁未通过"
            )
            raise ExperimentError(
                f"门禁未通过，禁止采纳为默认路由：{reason}", status_code=409,
            )
        variants = (
            self.db.query(ModelExperimentVariant)
            .filter(ModelExperimentVariant.experiment_id == experiment.id)
            .order_by(ModelExperimentVariant.id.asc())
            .all()
        )
        best = self._pick_best(variants)
        if best is None or not str(best.model or "").strip():
            raise ExperimentError("没有有效的 completed 胜者，禁止采纳", status_code=409)
        if variant_id is not None and variant_id != best.id:
            raise ExperimentError(
                "variant_id 不是该实验的胜者，禁止采纳", status_code=409,
            )
        winner = best

        active_rows = (
            self.db.query(ModelRoutingAdoption)
            .filter(ModelRoutingAdoption.status == "active")
            .order_by(ModelRoutingAdoption.id.desc())
            .all()
        )
        active = active_rows[0] if active_rows else None
        if (
            active is not None
            and active.experiment_id == experiment.id
            and active.variant_id == winner.id
        ):
            serialized = self._serialize_adoption(active)
            return {
                "adoption": serialized,
                "active": serialized,
                "unchanged": True,
                "message": "该实验胜者已是当前生效默认，无需重复采纳",
            }

        now = _utcnow()
        operator_id = getattr(operator, "id", None)
        operator_name = getattr(operator, "username", None)
        clean_scene = experiment.scene or DEFAULT_SCENE
        if active is not None:
            previous: Dict[str, Any] = {
                "kind": "adoption",
                "adoption_id": active.id,
                "experiment_id": active.experiment_id,
                "variant_id": active.variant_id,
                "provider": active.provider,
                "model": active.model,
                "prompt_version": active.prompt_version,
                "scene": active.scene,
            }
            previous_adoption_id: Optional[int] = active.id
            for row in active_rows:
                row.status = "superseded"
                row.ended_at = now
                row.ended_by_id = operator_id
                row.ended_by_name = operator_name
        else:
            previous = _runtime_default_snapshot()
            previous_adoption_id = None

        metrics = winner.metrics or {}
        snapshot: Dict[str, Any] = {
            "kind": "experiment_winner",
            "experiment_id": experiment.id,
            "experiment_name": experiment.name,
            "experiment_scene": clean_scene,
            "scene": clean_scene,
            "variant_id": winner.id,
            "label": winner.label,
            "provider": winner.provider,
            "model": winner.model,
            "prompt_version": winner.prompt_version or DEFAULT_PROMPT_VERSION,
            "pass_rate": metrics.get("pass_rate"),
            "avg_latency_ms": winner.avg_latency_ms,
            "gate_passed": bool(experiment.gate_passed),
            "gate_reason": experiment.gate_reason,
            "experiment_finished_at": (
                experiment.finished_at.isoformat() if experiment.finished_at else None
            ),
            "traffic_enabled_at_adoption": bool(experiment.traffic_enabled),
            "traffic_available_at_adoption": _traffic_globally_enabled(),
        }
        row = ModelRoutingAdoption(
            experiment_id=experiment.id,
            experiment_name=experiment.name,
            variant_id=winner.id,
            provider=winner.provider,
            model=winner.model,
            prompt_version=snapshot["prompt_version"],
            scene=clean_scene,
            status="active",
            snapshot=snapshot,
            previous=previous,
            previous_adoption_id=previous_adoption_id,
            note=note,
            operator_id=operator_id,
            operator_name=operator_name,
            adopted_at=now,
        )
        self.db.add(row)
        self.db.flush()
        # 重新绑定一个新 dict：原地修改已 flush 的 JSON 字段不会被 SQLAlchemy 标记为脏数据。
        snapshot = {**snapshot, "adoption_id": row.id}
        row.snapshot = snapshot
        self.db.commit()

        record_operation(
            self.db,
            operator,
            "experiment.routing_adopt",
            target_type="model_experiment",
            target_id=experiment.id,
            detail={
                "adoption_id": row.id,
                "experiment_id": experiment.id,
                "variant_id": winner.id,
                "provider": winner.provider,
                "model": winner.model,
                "prompt_version": snapshot["prompt_version"],
                "scene": clean_scene,
                "previous": previous,
                "traffic_enabled_at_adoption": bool(experiment.traffic_enabled),
            },
            request=request,
        )
        serialized = self._serialize_adoption(row)
        return {
            "adoption": serialized,
            "active": serialized,
            "unchanged": False,
            "message": (
                f"已采纳实验 {experiment.id} 的胜者 {winner.provider or 'auto'}/{winner.model} "
                f"为默认模型路由（版本 {row.id}）"
            ),
        }

    def rollback_adoption(self, *, operator: Any = None, request: Any = None) -> Dict[str, Any]:
        """一键回滚当前 active 采用版本到上一个 active 默认（版本或基线）。"""
        from app.services.system.audit_log import record_operation

        active = self._active_adoption_row()
        if active is None:
            raise ExperimentError("没有可回滚的 active 采用版本", status_code=409)
        now = _utcnow()
        operator_id = getattr(operator, "id", None)
        operator_name = getattr(operator, "username", None)

        previous_row: Optional[ModelRoutingAdoption] = None
        if active.previous_adoption_id:
            candidate = (
                self.db.query(ModelRoutingAdoption)
                .filter(ModelRoutingAdoption.id == active.previous_adoption_id)
                .first()
            )
            if candidate is not None and candidate.id != active.id:
                previous_row = candidate

        active.status = "rolled_back"
        active.ended_at = now
        active.ended_by_id = operator_id
        active.ended_by_name = operator_name

        if previous_row is not None:
            previous_row.status = "active"
            previous_row.ended_at = None
            previous_row.ended_by_id = None
            previous_row.ended_by_name = None
            restored: Dict[str, Any] = {
                "kind": "adoption",
                "adoption_id": previous_row.id,
                "provider": previous_row.provider,
                "model": previous_row.model,
                "scene": previous_row.scene,
            }
        else:
            prev = active.previous if isinstance(active.previous, dict) else {}
            baseline = _runtime_default_snapshot()
            restored = {
                "kind": "baseline",
                "adoption_id": None,
                "provider": prev.get("provider") if prev.get("kind") == "baseline" else baseline.get("provider"),
                "model": prev.get("model") if prev.get("kind") == "baseline" else baseline.get("model"),
                "scene": None,
            }
        self.db.commit()

        record_operation(
            self.db,
            operator,
            "experiment.routing_rollback",
            target_type="model_experiment",
            target_id=(
                active.experiment_id if active.experiment_id is not None else active.id
            ),
            detail={
                "rolled_back_adoption_id": active.id,
                "experiment_id": active.experiment_id,
                "previous_adoption_id": previous_row.id if previous_row is not None else None,
                "restored": restored,
            },
            request=request,
        )
        new_active = self._active_adoption_row()
        return {
            "rolled_back": self._serialize_adoption(active),
            "active": self._serialize_adoption(new_active) if new_active is not None else None,
            "restored": restored,
            "rollback": self._rollback_view(new_active),
            "message": (
                f"已回滚采纳版本 {active.id}，恢复为"
                + (
                    f"采纳版本 {previous_row.id}"
                    if previous_row is not None
                    else "采纳前的默认路由"
                )
            ),
        }

    def _apply_gate_result(
        self,
        experiment: ModelExperiment,
        variants: List[ModelExperimentVariant],
    ) -> Tuple[Optional[bool], str]:
        """对评分最高的 completed 变体执行门禁；失败建议回落默认模型（不切流量）。"""
        best = self._pick_best(variants)
        if best is None:
            return False, "所有变体均执行失败，门禁不通过；推荐回落默认模型"
        metrics = best.metrics or {}
        checks = self._evaluate_checks(experiment, metrics)
        failed = [c for c in checks if c["status"] == "fail"]
        insufficient = [c for c in checks if c["status"] == "insufficient_data"]

        def _fmt(c: Dict[str, Any]) -> str:
            actual = c["actual"]
            threshold = c["threshold"]
            actual_text = f"{actual:.4f}" if isinstance(actual, float) else str(actual)
            threshold_text = (
                f"{threshold:.4f}" if isinstance(threshold, float) else str(threshold)
            )
            return f"{c['label']}未达标（实际 {actual_text}，要求 {c['op']} {threshold_text}）"

        if failed:
            fallback = _default_fallback()
            return (
                False,
                "；".join(_fmt(c) for c in failed)
                + f"；推荐回落默认模型（provider={fallback.get('provider')}）",
            )
        if insufficient:
            details = "；".join(
                f"{c['label']}数据不足（阈值 {c['threshold']}）" for c in insufficient
            )
            return None, details + "；门禁数据不足，不能放行"
        return (
            True,
            f"全部门禁通过（候选 {best.label or best.model}）："
            f"pass_rate={metrics.get('pass_rate', 0):.4f}，"
            f"p95_latency_ms={metrics.get('p95_latency_ms')}",
        )

    def _run_variant(
        self,
        variant: ModelExperimentVariant,
        sample_ids: List[int],
        samples_by_id: Dict[int, GoldenSample],
    ) -> None:
        existing_metrics = variant.metrics if isinstance(variant.metrics, dict) else {}
        variant_config = existing_metrics.get("config")
        variant.status = "running"
        variant.started_at = _utcnow()
        variant.finished_at = None
        variant.error_message = None
        variant.completed_count = 0
        variant.passed_count = 0
        variant.failed_count = 0
        variant.error_count = 0
        variant.avg_latency_ms = None
        variant.total_tokens = None
        variant.estimated_cost = None
        variant.metrics = {}
        variant.results = []
        self.db.commit()

        results: List[Dict[str, Any]] = []
        latencies: List[float] = []
        similarities: List[float] = []
        completed_count = 0
        passed_count = 0
        failed_count = 0
        error_count = 0
        total_tokens = 0
        first_error: Optional[str] = None

        provider = None
        provider_error: Optional[str] = None
        try:
            provider = get_provider(variant.provider, model=variant.model)
        except Exception as exc:  # noqa: BLE001 - Provider 初始化失败也要落到变体结果里
            provider_error = _format_error(exc)

        try:
            for sample_id in sample_ids:
                sample = samples_by_id.get(sample_id)
                if sample is None:
                    message = "样本不存在（可能已被删除）"
                    error_count += 1
                    first_error = first_error or message
                    results.append(
                        {
                            "sample_id": sample_id,
                            "question": None,
                            "expected_answer": None,
                            "actual_answer": "",
                            "similarity": 0.0,
                            "passed": None,
                            "latency_ms": None,
                            "error": message,
                            "model": variant.model,
                            "provider": variant.provider,
                        }
                    )
                    continue

                question = sample.question or ""
                expected_raw = sample.expected_answer or ""
                row: Dict[str, Any] = {
                    "sample_id": sample.id,
                    "question": question,
                    "expected_answer": expected_raw,
                    "actual_answer": "",
                    "similarity": 0.0,
                    "passed": None,
                    "latency_ms": None,
                    "error": None,
                    "model": variant.model,
                    "provider": variant.provider,
                }

                if provider is None:
                    message = provider_error or "Provider 不可用"
                    error_count += 1
                    first_error = first_error or message
                    row["error"] = message
                    results.append(row)
                    continue

                try:
                    prompt = build_experiment_prompt(
                        question, variant.prompt_version or DEFAULT_PROMPT_VERSION,
                    )
                except Exception as exc:  # noqa: BLE001
                    message = _format_error(exc)
                    error_count += 1
                    first_error = first_error or message
                    row["error"] = message
                    results.append(row)
                    continue

                started = time.perf_counter()
                try:
                    raw_answer = provider.chat([{"role": "user", "content": prompt}])
                    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
                    actual = _stringify_answer(raw_answer)[:MAX_ACTUAL_ANSWER_CHARS]
                    completed_count += 1
                    latencies.append(latency_ms)
                    total_tokens += _estimate_tokens(prompt) + _estimate_tokens(actual)

                    norm_actual = _normalize(actual)
                    norm_expected = _normalize(expected_raw)
                    if norm_expected:
                        similarity = round(
                            SequenceMatcher(None, norm_actual, norm_expected).ratio(), 4,
                        )
                        is_passed = bool(
                            norm_actual
                            and (
                                norm_expected in norm_actual
                                or similarity >= SIMILARITY_THRESHOLD
                            )
                        )
                        similarities.append(similarity)
                        if is_passed:
                            passed_count += 1
                        else:
                            failed_count += 1
                    else:
                        # 无标准答案：记录回答与相似度，但不参与通过率分母。
                        similarity = 0.0
                        is_passed = None
                    row.update(
                        actual_answer=actual,
                        similarity=similarity,
                        passed=is_passed,
                        latency_ms=latency_ms,
                    )
                except Exception as exc:  # noqa: BLE001 - 单样本失败不影响其他样本
                    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
                    latencies.append(latency_ms)
                    message = _format_error(exc)
                    error_count += 1
                    first_error = first_error or message
                    row.update(
                        actual_answer="",
                        similarity=0.0,
                        passed=None,
                        latency_ms=latency_ms,
                        error=message,
                    )
                results.append(row)
        except Exception as exc:  # noqa: BLE001 - 防御性兜底：单变体异常不拖垮整个实验
            message = _format_error(exc)
            first_error = first_error or message
            error_count += 1

        if not sample_ids and first_error is None:
            first_error = "没有可运行的样本"
        if completed_count == 0 and first_error is None:
            first_error = "所有样本均执行失败"

        effective_total = passed_count + failed_count
        pass_rate = round(passed_count / effective_total, 4) if effective_total else 0.0
        avg_similarity = (
            round(sum(similarities) / len(similarities), 4) if similarities else 0.0
        )
        avg_latency = round(sum(latencies) / len(latencies), 2) if latencies else None
        p95_latency = None
        if latencies:
            sorted_latencies = sorted(latencies)
            p95_index = max(0, math.ceil(0.95 * len(sorted_latencies)) - 1)
            p95_latency = round(sorted_latencies[p95_index], 2)
        total_samples = len(sample_ids)
        failure_rate = (
            round((failed_count + error_count) / total_samples, 4)
            if total_samples else None
        )

        variant.results = results
        variant.completed_count = completed_count
        variant.passed_count = passed_count
        variant.failed_count = failed_count
        variant.error_count = error_count
        variant.avg_latency_ms = avg_latency
        variant.total_tokens = total_tokens
        variant.estimated_cost = None
        variant.status = "completed" if completed_count > 0 else "failed"
        variant.error_message = first_error
        variant.finished_at = _utcnow()
        final_metrics: Dict[str, Any] = {
            "pass_rate": pass_rate,
            "avg_similarity": avg_similarity,
            "avg_latency_ms": avg_latency if avg_latency is not None else 0.0,
            "p95_latency_ms": p95_latency,
            "total_tokens": total_tokens,
            "estimated_cost": None,
            # 没有真实定价/用量成本时不编造：保持 null，成本门禁会记 insufficient_data。
            "cost_per_sample": None,
            "effective_total": effective_total,
            "total_samples": total_samples,
            "completed_count": completed_count,
            "passed_count": passed_count,
            "failed_count": failed_count,
            "error_count": error_count,
            "failure_rate": failure_rate,
            "similarity_threshold": SIMILARITY_THRESHOLD,
        }
        if variant_config:
            final_metrics["config"] = variant_config
        variant.metrics = final_metrics
        self.db.commit()


def resolve_routed_model(
    db: Session,
    scene: str,
    identity: Any,
    default_model: Any,
) -> Dict[str, Any]:
    """解析某个场景/身份请求应命中的模型路由。

    优先级：
    1. 环境开关 ``EXPERIMENT_TRAFFIC_ENABLED=true`` 时，命中已启用且门禁通过、
       已到期的实验灰度桶 → reason="routed"；
    2. 否则若存在 status=active 且 scene 匹配的显式采纳版本 → 实际默认模型路由，
       reason="adopted_default"、source="adoption"、adoption_id=...；
    3. 否则回落调用方传入的 default_model（reason 说明未命中原因）。

    返回：``{model, provider, experiment_id, variant_id, adoption_id, source, reason}``。
    总开关默认关闭：关闭时即使库中有 traffic_enabled=True 的旧实验也不会分流。
    调用方（如 ChatService）负责实际使用返回的 provider/model。
    """
    default_provider: Optional[str] = None
    default_name: Any = default_model
    if isinstance(default_model, dict):
        default_name = default_model.get("model") or default_model.get("name")
        default_provider = default_model.get("provider")
    clean_scene = scene or DEFAULT_SCENE

    def _adopted_default() -> Optional[Dict[str, Any]]:
        row = (
            db.query(ModelRoutingAdoption)
            .filter(ModelRoutingAdoption.status == "active")
            .order_by(ModelRoutingAdoption.id.desc())
            .first()
        )
        if row is None or not str(row.model or "").strip():
            return None
        if (row.scene or DEFAULT_SCENE) != clean_scene:
            return None
        return {
            "model": row.model,
            "provider": row.provider,
            "experiment_id": row.experiment_id,
            "variant_id": row.variant_id,
            "adoption_id": row.id,
            "source": "adoption",
            "reason": "adopted_default",
        }

    def _fallback(reason: str) -> Dict[str, Any]:
        adopted = _adopted_default()
        if adopted is not None:
            return adopted
        return {
            "model": default_name,
            "provider": default_provider,
            "experiment_id": None,
            "variant_id": None,
            "adoption_id": None,
            "source": "default",
            "reason": reason,
        }

    now = _utcnow()
    experiments: List[ModelExperiment] = []
    if _traffic_globally_enabled():
        experiments = (
            db.query(ModelExperiment)
            .filter(
                ModelExperiment.traffic_enabled.is_(True),
                ModelExperiment.status == "completed",
                ModelExperiment.gate_passed.is_(True),
                ModelExperiment.scene == clean_scene,
                ModelExperiment.traffic_ratio > 0,
            )
            .order_by(ModelExperiment.id.desc())
            .all()
        )
    had_not_due = False
    for experiment in experiments:
        due = _as_utc(experiment.enabled_at)
        if due is None or due > now:
            # 计划已启用但未到生效时间：不路由，继续看是否有更旧的有效实验。
            had_not_due = True
            continue
        ratio = experiment.traffic_ratio
        if ratio is None or ratio <= 0:
            continue
        if ratio > 100:
            ratio = 100
        variants = (
            db.query(ModelExperimentVariant)
            .filter(ModelExperimentVariant.experiment_id == experiment.id)
            .all()
        )
        best = ExperimentService._pick_best(variants)
        if best is None:
            continue
        bucket = zlib.crc32(f"{experiment.id}:{identity}".encode("utf-8")) % 100
        if bucket < ratio:
            return {
                "model": best.model,
                "provider": best.provider,
                "experiment_id": experiment.id,
                "variant_id": best.id,
                "adoption_id": None,
                "source": "experiment",
                "reason": "routed",
            }
        # 最新且符合条件的实验已确定，未命中该桶即回落默认模型，不再叠加旧实验。
        return _fallback("outside_traffic_ratio")
    return _fallback("scheduled_not_due" if had_not_due else "no_eligible_experiment")
