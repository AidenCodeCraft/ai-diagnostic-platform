"""模型/版本对比实验服务单测：fake provider，不依赖真实 LLM。"""

from __future__ import annotations

import json
import types
import zlib
from datetime import datetime, timedelta, timezone

import pytest

import app.services.quality.experiment_service as experiment_module
from app.models import GoldenSample, ModelExperiment, ModelExperimentVariant, ModelRoutingAdoption
from app.models.system.admin_audit import AdminAuditLog
from app.services.quality.experiment_service import (
    ExperimentError,
    ExperimentService,
    build_experiment_prompt,
    load_experiment_prompt_template,
    resolve_routed_model,
)


def _seed_sample(db, question, expected_answer, *, status="approved"):
    sample = GoldenSample(
        question=question,
        expected_answer=expected_answer,
        expected_conclusion="answered",
        status=status,
    )
    db.add(sample)
    db.flush()
    return sample


class FakeProvider:
    def __init__(self, provider: str, model: str, calls: list):
        self.provider = provider
        self.model = model
        self.calls = calls

    def chat(self, messages):
        assert isinstance(messages, list) and len(messages) == 1
        assert messages[0]["role"] == "user"
        prompt = messages[0]["content"]
        self.calls.append((self.provider, self.model, prompt))
        # 真正按 (provider, model) 区分回答：旧实现只传 provider 时 model=None，
        # 会落到兜底错误回答，相关的通过率/推荐断言会直接失败。
        if (self.provider, self.model) == ("fake-fast", "fast-model"):
            if "设备无法联网" in prompt:
                raise RuntimeError("provider boom")
            if "设备黑屏怎么办" in prompt:
                return "完全无关的回答"
            return "只是占位回答"
        if (self.provider, self.model) in (
            ("fake-good", "slow-model"),
            ("fake-sched", "sched-model"),
            ("fake-half", "half-model"),
        ):
            if "设备黑屏怎么办" in prompt:
                return "检查电源适配器并重启设备"
            if "设备无法联网" in prompt:
                return "检查网络连接并重启路由器"
        if self.provider == "fake-bad":
            return "完全错误"
        return "未按显式 provider/model 调用时的错误回答"


def _install_provider(monkeypatch, calls):
    def fake_get_provider(provider=None, *, model=None):
        calls.append(("get_provider", provider, model))
        return FakeProvider(str(provider), str(model), calls)

    monkeypatch.setattr(experiment_module, "get_provider", fake_get_provider)


def test_create_run_metrics_recommendation_and_idempotency(db_session, monkeypatch):
    s1 = _seed_sample(db_session, "设备黑屏怎么办", "检查电源适配器并重启设备")
    s2 = _seed_sample(db_session, "设备无法联网", "检查网络连接并重启路由器")
    s3 = _seed_sample(db_session, "没有标准答案", "")
    db_session.commit()
    service = ExperimentService(db_session)
    detail = service.create(
        name="模型实验",
        models=[
            {"model": "fast-model", "provider": "fake-fast", "label": "快模型"},
            {"model": "slow-model", "provider": "fake-good"},
            {"model": "slow-model", "provider": "fake-good"},  # 重复变体被去掉
        ],
        sample_ids=[s3.id, s1.id, s2.id],
        created_by=7,
    )
    assert detail["status"] == "pending"
    assert detail["total_samples"] == 3
    assert detail["sample_ids"] == [s3.id, s1.id, s2.id]
    assert detail["created_by"] == 7
    assert detail["traffic_ratio"] == 100
    assert len(detail["variants"]) == 2
    assert all(v["status"] == "pending" for v in detail["variants"])

    calls = []
    _install_provider(monkeypatch, calls)
    result = service.run(detail["id"])
    # 实验必须把显式 provider 与变体指定的 model 一起传给解析函数。
    assert [c for c in calls if c[0] == "get_provider"] == [
        ("get_provider", "fake-fast", "fast-model"),
        ("get_provider", "fake-good", "slow-model"),
    ]
    chat_calls = [c for c in calls if c[0] != "get_provider"]
    assert len(chat_calls) == 6
    assert {(c[0], c[1]) for c in chat_calls} == {
        ("fake-fast", "fast-model"), ("fake-good", "slow-model"),
    }
    assert result["status"] == "completed"
    assert result["gate_passed"] is True
    assert result["gate_result"]["status"] == "passed"
    assert result["started_at"] and result["finished_at"]
    by_model = {v["model"]: v for v in result["variants"]}
    fast = by_model["fast-model"]
    slow = by_model["slow-model"]
    assert fast["status"] == "completed" and slow["status"] == "completed"

    # fast：s1 失败、s2 异常、s3 空标准答案完成但不计入 pass/fail
    fm = fast["metrics"]
    assert fast["completed_count"] == 2
    assert fast["passed_count"] == 0 and fast["failed_count"] == 1 and fast["error_count"] == 1
    assert fm["effective_total"] == 1
    assert fm["pass_rate"] == 0.0
    assert fm["failure_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert fm["total_samples"] == 3
    assert fm["similarity_threshold"] == 0.35
    rows = {r["sample_id"]: r for r in fast["results"]}
    assert rows[s1.id]["passed"] is False and rows[s1.id]["error"] is None
    assert "RuntimeError" in rows[s2.id]["error"]
    assert rows[s3.id]["passed"] is None and rows[s3.id]["error"] is None
    assert rows[s1.id]["model"] == "fast-model" and rows[s1.id]["provider"] == "fake-fast"

    # slow：2 个有标准答案的全通过，第 3 个无标准答案不计分母
    sm = slow["metrics"]
    assert slow["completed_count"] == 3
    assert slow["passed_count"] == 2 and slow["failed_count"] == 0 and slow["error_count"] == 0
    assert sm["effective_total"] == 2
    assert sm["pass_rate"] == 1.0
    assert sm["failure_rate"] == 0.0
    assert all(v["error_message"] in (None, "RuntimeError: provider boom") for v in result["variants"])
    # 只有存在错误样本的 fast 变体带首条错误摘要
    assert "RuntimeError: provider boom" in (fast["error_message"] or "")

    rec = result["recommendation"]
    assert rec["model"] == "slow-model" and rec["provider"] == "fake-good"
    assert rec["pass_rate"] == 1.0 and rec["reason"]
    assert result["traffic_enabled"] is False and result["traffic_state"] == "disabled"

    # 幂等：completed 后直接返回详情，不再调用 provider
    calls_before = list(calls)
    again = service.run(detail["id"])
    assert calls == calls_before
    assert again["status"] == "completed"

    # 列表包含 variants 且可按 status 过滤；列表不内嵌 results
    listed = service.list(status="completed")
    assert listed["total"] == 1
    assert listed["items"][0]["variants"]
    assert "results" not in listed["items"][0]["variants"][0]
    assert service.list(status="pending")["total"] == 0


def test_pick_best_prefers_pass_rate_then_latency():
    a = ModelExperimentVariant(
        id=1, experiment_id=1, label="a", provider="p", model="m1", status="completed",
        metrics={"pass_rate": 0.8, "avg_similarity": 0.9}, avg_latency_ms=1.0,
    )
    b = ModelExperimentVariant(
        id=2, experiment_id=1, label="b", provider="p", model="m2", status="completed",
        metrics={"pass_rate": 1.0, "avg_similarity": 0.5}, avg_latency_ms=99.0,
    )
    c = ModelExperimentVariant(
        id=3, experiment_id=1, label="c", provider="p", model="m3", status="completed",
        metrics={"pass_rate": 1.0, "avg_similarity": 0.5}, avg_latency_ms=5.0,
    )
    d = ModelExperimentVariant(
        id=4, experiment_id=1, label="d", provider="p", model="m4", status="failed",
        metrics={"pass_rate": 1.0}, avg_latency_ms=0.1,
    )
    assert ExperimentService._pick_best([a, b, c, d]).model == "m3"
    rec = ExperimentService._recommendation([a, b, c, d])
    assert rec["model"] == "m3" and rec["variant_id"] == 3


def test_create_validation_and_sample_selection(db_session):
    bad_sample = _seed_sample(db_session, "未审核", "x", status="pending")
    approved = _seed_sample(db_session, "已通过1", "答案1")
    approved2 = _seed_sample(db_session, "已通过2", "答案2")
    db_session.commit()
    service = ExperimentService(db_session)

    with pytest.raises(ExperimentError):
        service.create(name="", models=["m"])
    with pytest.raises(ExperimentError):
        service.create(name="x", models=[])
    with pytest.raises(ExperimentError):
        service.create(name="x", models=[f"m{i}" for i in range(6)])
    with pytest.raises(ExperimentError):
        service.create(name="x", models=["m"], sample_count=0)
    with pytest.raises(ExperimentError):
        service.create(name="x", models=["m"], sample_count=21)
    with pytest.raises(ExperimentError):
        service.create(name="x", models=["m"], sample_ids=[bad_sample.id])
    with pytest.raises(ExperimentError):
        service.create(name="x", models=["m"], sample_ids=[999999])
    with pytest.raises(ExperimentError):
        service.create(name="x", models=["m"], sample_ids=[approved.id, 999999])
    with pytest.raises(ExperimentError):
        service.create(name="x", models="m")
    with pytest.raises(ExperimentError) as exc:
        service.get(999999)
    assert exc.value.status_code == 404

    # 未指定 sample_ids：approved 按 id asc 取前 sample_count 个
    created = service.create(name="默认取样", models=["m"], sample_count=1)
    assert created["sample_ids"] == [approved.id]
    assert created["total_samples"] == 1
    # 默认/大小写不同的 prompt_version 均规范化为当前唯一模板版本 v1；
    # 归一后相同的 (model, provider, prompt_version) 去重为单个变体。
    single = service.create(
        name="提示词版本归一",
        variants=[
            {"model": "m"},
            {"model": "m", "prompt_version": "V1"},
            {"model": "m", "prompt_version": "v1"},
        ],
        sample_ids=[approved2.id],
    )
    assert len(single["variants"]) == 1
    assert single["variants"][0]["prompt_version"] == "v1"
    assert created["variants"][0]["prompt_version"] == "v1"
    # 当前仅提供 v1 模板：拒绝对比未提供的 prompt_version（顶层/变体均校验）。
    with pytest.raises(ExperimentError) as exc:
        service.create(
            name="不存在的提示词版本对比",
            variants=[
                {"model": "m", "prompt_version": "v1"},
                {"model": "m", "prompt_version": "v2"},
            ],
            sample_ids=[approved2.id],
        )
    assert exc.value.status_code == 422 and "v2" in str(exc.value)
    for kwargs in (
        {"models": ["m"], "prompt_version": "v2"},
        {"variants": [{"model": "m", "prompt_version": "v2"}], "prompt_version": "v1"},
    ):
        with pytest.raises(ExperimentError) as exc:
            service.create(name="不支持的版本", sample_ids=[approved2.id], **kwargs)
        assert exc.value.status_code == 422 and "v2" in str(exc.value)


def test_prompt_version_selects_real_template(db_session, monkeypatch):
    sample = _seed_sample(db_session, "设备黑屏怎么办", "检查电源适配器并重启设备")
    db_session.commit()
    calls = []
    _install_provider(monkeypatch, calls)
    service = ExperimentService(db_session)
    exp = service.create(
        name="模板执行", models=[{"model": "fast-model", "provider": "fake-fast", "prompt_version": "v1"}],
        sample_ids=[sample.id],
    )
    result = service.run(exp["id"])
    variant = result["variants"][0]
    assert variant["prompt_version"] == "v1" and variant["status"] == "completed"
    chat_calls = [c for c in calls if c[0] != "get_provider"]
    assert len(chat_calls) == 1
    provider, model, prompt = chat_calls[0]
    assert (provider, model) == ("fake-fast", "fast-model")
    # 实际下发的 prompt 来自 version→模板文件 的映射，不是临时拼的字符串。
    expected_prompt = load_experiment_prompt_template("model_experiment_v1.txt").replace(
        "{question}", "设备黑屏怎么办",
    )
    assert prompt == expected_prompt == build_experiment_prompt("设备黑屏怎么办", "v1")
    assert build_experiment_prompt("设备黑屏怎么办", "V1") == expected_prompt
    assert "检查电源适配器并重启设备" not in prompt  # 不泄漏标准答案
    with pytest.raises(ExperimentError):
        build_experiment_prompt("问题", "v2")


def test_get_provider_explicit_model_keeps_adapter(monkeypatch):
    """真实解析函数必须把显式 model 透传给对应适配器，而不是 provider 默认模型。"""
    from app.services.knowledge import provider_registry as registry_module
    from app.services.providers.deepseek_provider import DeepSeekProvider
    from app.services.providers.mock_provider import MockProvider
    from app.services.providers.openai_compatible_provider import OpenAICompatibleProvider

    monkeypatch.setattr(registry_module, "_load_admin_config", lambda: {})
    monkeypatch.setattr(registry_module, "_get_model_config", lambda _name: None)

    ds = experiment_module.get_provider("deepseek", model="deepseek-reasoner-explicit")
    assert isinstance(ds, DeepSeekProvider)
    assert ds.model == "deepseek-reasoner-explicit"

    # admin 常见别名 openai / openai-compatible 归一为 openai_compatible 适配器。
    for alias in ("openai", "openai_compatible", "openai-compatible"):
        oc = experiment_module.get_provider(alias, model="custom-gpt-model")
        assert isinstance(oc, OpenAICompatibleProvider)
        assert oc.model == "custom-gpt-model"

    mock_provider = experiment_module.get_provider("mock", model="mock-labeled-model")
    assert isinstance(mock_provider, MockProvider)

    with pytest.raises(ValueError, match="不支持的 provider"):
        experiment_module.get_provider("not-a-provider", model="m")

    # 同 provider 的模型配置（api_key/base_url）复用，显式 model 不被配置里的 model 覆盖。
    monkeypatch.setattr(
        registry_module,
        "_get_model_config",
        lambda name: {
            "model": name,
            "provider": "openai_compatible",
            "api_key": "test-key",
            "base_url": "https://example.test/v1/chat/completions",
        },
    )
    configured = experiment_module.get_provider("openai_compatible", model="configured-model")
    assert isinstance(configured, OpenAICompatibleProvider)
    assert configured.model == "configured-model"
    assert configured.api_key == "test-key"
    assert configured.base_url == "https://example.test/v1/chat/completions"

    # 模型配置属于另一个 provider 时不得把那家的 key/base_url 透给显式适配器。
    monkeypatch.setattr(
        registry_module,
        "_get_model_config",
        lambda name: {
            "model": name,
            "provider": "deepseek",
            "api_key": "wrong-provider-key",
            "base_url": "https://wrong-provider.test/v1",
        },
    )
    mismatched = experiment_module.get_provider("openai_compatible", model="shared-model")
    assert isinstance(mismatched, OpenAICompatibleProvider)
    assert mismatched.model == "shared-model"
    assert mismatched.api_key != "wrong-provider-key"
    assert mismatched.base_url != "https://wrong-provider.test/v1"

    # 未指定 provider 时走既有模型名路由；旧的单参数调用也保持兼容委托。
    seen_names = []

    def fake_registry_get_provider(self, selected=None):
        seen_names.append(selected)
        return "routed-by-model"

    monkeypatch.setattr(registry_module.ProviderRegistry, "get_provider", fake_registry_get_provider)
    assert experiment_module.get_provider(None, model="auto-model") == "routed-by-model"
    assert experiment_module.get_provider("legacy-provider-or-model") == "routed-by-model"
    assert seen_names == ["auto-model", "legacy-provider-or-model"]


def test_gates_traffic_switch_and_routing_resolver(db_session, monkeypatch):
    # 这是验证“环境显式开启后”的行为：安全默认关闭场景由独立用例覆盖。
    from app.core.config import settings

    monkeypatch.setattr(settings, "EXPERIMENT_TRAFFIC_ENABLED", True)
    pass_sample = _seed_sample(db_session, "设备黑屏怎么办", "检查电源适配器并重启设备")
    fail_sample = _seed_sample(db_session, "不会的问题", "标准答案")
    db_session.commit()
    calls = []
    _install_provider(monkeypatch, calls)
    service = ExperimentService(db_session)
    default = {"model": "default-model", "provider": "mock"}

    # 1) 门禁失败：不可启用流量，resolver 回落默认
    bad = service.create(name="失败实验", models=[{"model": "bad", "provider": "fake-bad"}], sample_ids=[fail_sample.id])
    bad_run = service.run(bad["id"])
    assert bad_run["status"] == "completed"
    assert bad_run["gate_passed"] is False
    assert bad_run["gate_result"]["status"] == "failed"
    with pytest.raises(ExperimentError) as exc:
        service.set_traffic(bad["id"], enabled=True)
    assert exc.value.status_code == 409
    routed = resolve_routed_model(db_session, "knowledge_qa", "u1", default)
    assert routed["model"] == "default-model" and routed["experiment_id"] is None
    assert routed["reason"] == "no_eligible_experiment"

    # 2) 计划启用未到期：enabled=true 但 effective=false；resolver 不路由
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    sched = service.create(
        name="计划实验",
        models=[{"model": "sched-model", "provider": "fake-sched"}],
        sample_ids=[pass_sample.id], enabled_at=future,
    )
    run_sched = service.run(sched["id"])
    assert run_sched["gate_passed"] is True
    assert run_sched["traffic_state"] == "disabled"
    blocked = service.set_traffic(sched["id"], enabled=True)
    assert blocked["traffic_enabled"] is True
    assert blocked["traffic_state"] == "scheduled"
    assert blocked["traffic_effective"] is False
    routed = resolve_routed_model(db_session, "knowledge_qa", "u1", default)
    assert routed["model"] == "default-model" and routed["reason"] == "scheduled_not_due"

    # 3) 显式到期时间后生效，错误场景回落
    active = service.set_traffic(sched["id"], enabled=True, enabled_at="2020-01-01T00:00:00Z")
    assert active["traffic_state"] == "active" and active["traffic_effective"] is True
    routed = resolve_routed_model(db_session, "knowledge_qa", "u1", "plain-default")
    assert routed["model"] == "sched-model" and routed["provider"] == "fake-sched"
    assert routed["experiment_id"] == sched["id"] and routed["reason"] == "routed"
    assert routed["variant_id"] == active["variants"][0]["id"]
    # 流量路由返回的 (provider, model) 与实验实际调用 Provider 的参数完全一致。
    assert ("get_provider", routed["provider"], routed["model"]) in calls
    assert any(
        isinstance(call, tuple) and call[:2] == (routed["provider"], routed["model"])
        for call in calls
    )
    wrong_scene = resolve_routed_model(db_session, "log_diagnosis", "u1", default)
    assert wrong_scene["model"] == "default-model" and wrong_scene["reason"] == "no_eligible_experiment"

    # 停用后回落
    stopped = service.set_traffic(sched["id"], enabled=False)
    assert stopped["traffic_enabled"] is False and stopped["traffic_state"] == "disabled"
    assert stopped["stopped_at"] is not None
    routed = resolve_routed_model(db_session, "knowledge_qa", "u1", default)
    assert routed["experiment_id"] is None

    # 4) 50% 分桶：crc32(f"{experiment.id}:{identity}") % 100 确定性命中/未命中
    half = service.create(
        name="半量实验", models=[{"model": "half-model", "provider": "fake-half"}],
        sample_ids=[pass_sample.id], traffic_ratio=50,
    )
    half_run = service.run(half["id"])
    assert half_run["gate_passed"] is True
    service.set_traffic(half["id"], enabled=True)
    in_user = out_user = None
    for i in range(200):
        identity = f"user-{i}"
        bucket = zlib.crc32(f"{half['id']}:{identity}".encode("utf-8")) % 100
        if bucket < 50 and in_user is None:
            in_user = identity
        if bucket >= 50 and out_user is None:
            out_user = identity
        if in_user and out_user:
            break
    assert in_user and out_user
    hit1 = resolve_routed_model(db_session, "knowledge_qa", in_user, default)
    hit2 = resolve_routed_model(db_session, "knowledge_qa", in_user, default)
    assert hit1 == hit2 and hit1["model"] == "half-model" and hit1["reason"] == "routed"
    miss = resolve_routed_model(db_session, "knowledge_qa", out_user, default)
    assert miss["model"] == "default-model" and miss["experiment_id"] is None
    assert miss["reason"] == "outside_traffic_ratio"

    # 5) 非法开关参数
    with pytest.raises(ExperimentError):
        service.set_traffic(half["id"], enabled="yes")
    with pytest.raises(ExperimentError):
        service.set_traffic(half["id"], enabled=True, enabled_at="not-a-date")


def test_run_marks_all_failed_when_provider_init_fails(db_session, monkeypatch):
    sample = _seed_sample(db_session, "设备黑屏怎么办", "检查电源适配器并重启设备")
    db_session.commit()
    service = ExperimentService(db_session)
    exp = service.create(name="异常实验", models=["x"], sample_ids=[sample.id])

    seen_args = []

    def boom(provider=None, *, model=None):
        seen_args.append((provider, model))
        raise RuntimeError("no provider")

    monkeypatch.setattr(experiment_module, "get_provider", boom)
    result = service.run(exp["id"])
    assert seen_args == [(None, "x")]  # provider 为空也仍显式传 model
    assert result["status"] == "failed"
    assert result["gate_passed"] is False
    variant = result["variants"][0]
    assert variant["status"] == "failed"
    assert variant["error_count"] == 1
    assert "RuntimeError: no provider" in variant["results"][0]["error"]
    assert result["error_message"]


def test_chat_service_respects_routed_provider_and_model(monkeypatch):
    """主聊天路径必须委托实验路由的 (provider, model)，不能只按模型名兜底。"""
    from app.services.chat.chat_service import ChatService

    seen = []

    class RoutedProvider:
        pass

    def fake_get_provider(provider=None, *, model=None):
        seen.append((provider, model))
        return RoutedProvider()

    monkeypatch.setattr(experiment_module, "get_provider", fake_get_provider)
    provider = ChatService._get_provider("variant-model", "deepseek")
    assert isinstance(provider, RoutedProvider)
    assert seen == [("deepseek", "variant-model")]

    # 未命中实验时必须继续按旧模型名注册表解析，不能把 base_model 当 provider。
    monkeypatch.setattr(
        ChatService, "_provider_registry", type(
            "Registry", (), {"get_provider": lambda self, name: ("legacy", name)},
        )(),
    )
    assert ChatService._get_provider("deepseek-chat", None) == ("legacy", "deepseek-chat")


# ---------------------------------------------------------------------------
# P2：实验自动线上分流安全默认关闭
# ---------------------------------------------------------------------------


def test_traffic_default_disabled_blocks_enable_but_offline_experiment_works(db_session, monkeypatch):
    from app.core.config import Settings, settings

    # 代码默认值本身必须是 false，不能依赖某个环境变量或 UI 隐藏。
    assert Settings.model_fields["EXPERIMENT_TRAFFIC_ENABLED"].default is False
    monkeypatch.setattr(settings, "EXPERIMENT_TRAFFIC_ENABLED", False)
    sample = _seed_sample(db_session, "设备黑屏怎么办", "检查电源适配器并重启设备")
    db_session.commit()
    calls = []
    _install_provider(monkeypatch, calls)
    service = ExperimentService(db_session)
    exp = service.create(
        name="默认关闭仅离线",
        models=[{"model": "slow-model", "provider": "fake-good"}],
        sample_ids=[sample.id],
        enabled_at="2020-01-01T00:00:00Z",
    )

    # 离线实验全流程（创建/运行/指标/结果/推荐/对比）不受开关影响。
    result = service.run(exp["id"])
    assert result["status"] == "completed" and result["gate_passed"] is True
    assert result["variants"][0]["status"] == "completed"
    assert result["variants"][0]["metrics"]["pass_rate"] == 1.0
    assert result["variants"][0]["results"]
    assert result["recommendation"]["model"] == "slow-model"
    assert result["traffic_enabled"] is False
    assert result["traffic_available"] is False
    assert result["traffic_effective"] is False
    assert result["traffic_state"] == "disabled"
    assert result["traffic_env_switch"] == "EXPERIMENT_TRAFFIC_ENABLED"
    assert "EXPERIMENT_TRAFFIC_ENABLED=false" in result["traffic_blocked_reason"]

    # 默认部署下管理员也不能启用线上自动分流，明确 409。
    with pytest.raises(ExperimentError) as exc:
        service.set_traffic(exp["id"], enabled=True)
    assert exc.value.status_code == 409
    assert "EXPERIMENT_TRAFFIC_ENABLED=false" in str(exc.value)
    detail = service.get(exp["id"])
    assert detail["traffic_enabled"] is False and detail["traffic_state"] == "disabled"
    assert detail["variants"][0]["results"] == result["variants"][0]["results"]

    # 关闭操作仍允许且幂等；不会误报成已生效。
    stopped = service.set_traffic(exp["id"], enabled=False)
    assert stopped["traffic_enabled"] is False and stopped["traffic_state"] == "disabled"
    assert stopped["traffic_effective"] is False

    # 历史遗留的 traffic_enabled=True 数据行：默认环境仍不分流，详情如实给 blocked/原因。
    row = db_session.query(ModelExperiment).filter(ModelExperiment.id == exp["id"]).one()
    row.traffic_enabled = True
    row.enabled_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db_session.commit()
    legacy = service.get(exp["id"])
    assert legacy["traffic_enabled"] is True
    assert legacy["traffic_state"] == "blocked"
    assert legacy["traffic_effective"] is False
    assert legacy["traffic_available"] is False
    assert "EXPERIMENT_TRAFFIC_ENABLED=false" in legacy["traffic_blocked_reason"]
    routed = resolve_routed_model(db_session, "knowledge_qa", "user-1", {"model": "default-model"})
    assert routed["model"] == "default-model"
    assert routed["experiment_id"] is None and routed["adoption_id"] is None
    assert routed["source"] == "default" and routed["reason"] == "no_eligible_experiment"

    state = service.get_adoption_state()
    assert state["active"] is None
    assert state["traffic"]["available"] is False
    assert state["traffic"]["env_switch"] == "EXPERIMENT_TRAFFIC_ENABLED"
    assert "EXPERIMENT_TRAFFIC_ENABLED=false" in state["traffic"]["reason"]


# ---------------------------------------------------------------------------
# P2：实验胜者受控采纳为默认 + 版本审计 + 回滚
# ---------------------------------------------------------------------------


def test_adopt_requires_confirm_and_valid_winner(db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "EXPERIMENT_TRAFFIC_ENABLED", False)
    sample = _seed_sample(db_session, "设备黑屏怎么办", "检查电源适配器并重启设备")
    fail_sample = _seed_sample(db_session, "不会的问题", "标准答案")
    db_session.commit()
    calls = []
    _install_provider(monkeypatch, calls)
    service = ExperimentService(db_session)
    exp = service.create(
        name="可采纳实验",
        models=[{"model": "slow-model", "provider": "fake-good"}],
        sample_ids=[sample.id],
    )
    pending = service.create(
        name="未完成实验",
        models=[{"model": "slow-model", "provider": "fake-good"}],
        sample_ids=[sample.id],
    )
    bad = service.create(
        name="门禁失败实验",
        models=[{"model": "bad-model", "provider": "fake-bad"}],
        sample_ids=[fail_sample.id],
    )
    no_winner = service.create(
        name="无胜者实验",
        models=[{"model": "slow-model", "provider": "fake-good"}],
        sample_ids=[sample.id],
    )
    good_run = service.run(exp["id"])
    bad_run = service.run(bad["id"])
    assert good_run["status"] == "completed" and good_run["gate_passed"] is True
    assert bad_run["status"] == "completed" and bad_run["gate_passed"] is False
    winner_id = good_run["recommendation"]["variant_id"]

    # 人工构造“已完成且门禁通过但没有任何 completed 变体”的数据，覆盖无有效胜者分支。
    row = db_session.query(ModelExperiment).filter(ModelExperiment.id == no_winner["id"]).one()
    row.status = "completed"
    row.gate_passed = True
    row.gate_reason = "manual"
    db_session.commit()

    default = {"model": "default-model", "provider": "mock"}
    operator = types.SimpleNamespace(id=3, username="admin")
    before = resolve_routed_model(db_session, "knowledge_qa", "user:7", default)
    assert before["model"] == "default-model" and before["source"] == "default"

    # 必须显式 confirm=true（严格布尔）。
    for confirm in (None, False, "true", 1):
        with pytest.raises(ExperimentError) as exc:
            service.adopt(exp["id"], confirm=confirm)
        assert exc.value.status_code == 400

    # 非法实验 / 未完成 / 门禁失败 / 无胜者 / 非胜者 variant：全部拒绝且不改生效配置。
    with pytest.raises(ExperimentError) as exc:
        service.adopt(999999, confirm=True)
    assert exc.value.status_code == 404
    for invalid_id in (pending["id"], bad["id"], no_winner["id"]):
        with pytest.raises(ExperimentError) as exc:
            service.adopt(invalid_id, confirm=True)
        assert exc.value.status_code == 409
    with pytest.raises(ExperimentError) as exc:
        service.adopt(exp["id"], confirm=True, variant_id=999999)
    assert exc.value.status_code == 409
    with pytest.raises(ExperimentError) as exc:
        service.adopt(exp["id"], confirm=True, note="x" * 501)
    assert exc.value.status_code == 422
    assert db_session.query(ModelRoutingAdoption).count() == 0
    assert db_session.query(AdminAuditLog).filter(
        AdminAuditLog.action.in_(("experiment.routing_adopt", "experiment.routing_rollback")),
    ).count() == 0
    assert resolve_routed_model(db_session, "knowledge_qa", "user:7", default)["model"] == "default-model"

    # 显式采纳胜者：保存完整审计快照并立即成为默认路由。
    adopted = service.adopt(
        exp["id"], confirm=True, variant_id=winner_id, note=" 评估通过 ", operator=operator,
    )
    assert adopted["unchanged"] is False and adopted["message"]
    active = adopted["adoption"]
    assert active == adopted["active"]
    adoption_id = active["adoption_id"]
    assert active["version"] == adoption_id and active["status"] == "active"
    assert active["experiment_id"] == exp["id"] and active["experiment_name"] == "可采纳实验"
    assert active["variant_id"] == winner_id
    assert active["provider"] == "fake-good" and active["model"] == "slow-model"
    assert active["prompt_version"] == "v1" and active["scene"] == "knowledge_qa"
    assert active["adopted_by"] == {"id": 3, "username": "admin"}
    assert active["adopted_at"] is not None
    assert active["note"] == "评估通过"
    assert active["ended_at"] is None and active["ended_by"] is None
    assert active["previous"]["kind"] == "baseline"
    assert "model" in active["previous"] and "provider" in active["previous"]
    snapshot = active["snapshot"]
    assert snapshot["kind"] == "experiment_winner"
    assert snapshot["adoption_id"] == adoption_id
    assert snapshot["experiment_id"] == exp["id"] and snapshot["variant_id"] == winner_id
    assert snapshot["provider"] == "fake-good" and snapshot["model"] == "slow-model"
    assert snapshot["prompt_version"] == "v1" and snapshot["gate_passed"] is True
    assert snapshot["pass_rate"] == 1.0
    assert snapshot["traffic_enabled_at_adoption"] is False
    assert snapshot["traffic_available_at_adoption"] is False
    # 快照/审计不保存任何密钥字段。
    serialized = json.dumps(adopted, ensure_ascii=False, default=str).lower()
    assert "api_key" not in serialized and "secret" not in serialized

    # 采纳不自动开启线上实验分流，也不改写实验配置。
    exp_row = db_session.query(ModelExperiment).filter(ModelExperiment.id == exp["id"]).one()
    assert exp_row.traffic_enabled is False
    exp_detail = service.get(exp["id"])
    assert exp_detail["traffic_enabled"] is False and exp_detail["traffic_state"] == "disabled"
    assert exp_detail["traffic_effective"] is False
    assert settings.EXPERIMENT_TRAFFIC_ENABLED is False

    # 默认聊天路由解析真实切换到 active 采用版本；其它场景仍回落默认。
    routed = resolve_routed_model(db_session, "knowledge_qa", "user:7", default)
    assert routed == {
        "model": "slow-model",
        "provider": "fake-good",
        "experiment_id": exp["id"],
        "variant_id": winner_id,
        "adoption_id": adoption_id,
        "source": "adoption",
        "reason": "adopted_default",
    }
    other_scene = resolve_routed_model(db_session, "log_diagnosis", "user:7", default)
    assert other_scene["model"] == "default-model" and other_scene["adoption_id"] is None
    assert other_scene["source"] == "default"

    state = service.get_adoption_state()
    assert state["active"]["adoption_id"] == adoption_id
    assert state["rollback"]["available"] is True
    assert state["rollback"]["target_kind"] == "baseline"
    assert state["rollback"]["target"] is None
    assert len(state["history"]) == 1
    assert [item["experiment_id"] for item in state["adoptable"]] == [exp["id"]]
    assert state["adoptable"][0]["is_active"] is True

    # 重复采纳同一胜者：幂等，不新增版本/审计。
    again = service.adopt(exp["id"], confirm=True, operator=operator)
    assert again["unchanged"] is True
    assert again["adoption"]["adoption_id"] == adoption_id
    assert db_session.query(ModelRoutingAdoption).count() == 1
    audits = db_session.query(AdminAuditLog).filter(
        AdminAuditLog.action == "experiment.routing_adopt",
    ).all()
    assert len(audits) == 1
    assert audits[0].operator_id == 3 and audits[0].operator_name == "admin"
    audit_detail = json.loads(audits[0].detail)
    assert audit_detail["adoption_id"] == adoption_id
    assert audit_detail["experiment_id"] == exp["id"] and audit_detail["variant_id"] == winner_id
    assert audit_detail["provider"] == "fake-good" and audit_detail["model"] == "slow-model"
    assert audit_detail["previous"]["kind"] == "baseline"
    assert audit_detail["traffic_enabled_at_adoption"] is False

    # 一键回滚到采纳前的默认基线，并记录操作者/时间/审计。
    rollback_operator = types.SimpleNamespace(id=4, username="ops-admin")
    rolled = service.rollback_adoption(operator=rollback_operator)
    assert rolled["rolled_back"]["adoption_id"] == adoption_id
    assert rolled["rolled_back"]["status"] == "rolled_back"
    assert rolled["rolled_back"]["ended_by"] == {"id": 4, "username": "ops-admin"}
    assert rolled["rolled_back"]["ended_at"] is not None
    assert rolled["active"] is None
    assert rolled["restored"]["kind"] == "baseline"
    assert rolled["restored"]["adoption_id"] is None
    assert rolled["restored"]["model"] == active["previous"]["model"]
    assert rolled["restored"]["provider"] == active["previous"]["provider"]
    assert rolled["rollback"] == {"available": False, "target": None, "target_kind": None}
    assert resolve_routed_model(db_session, "knowledge_qa", "user:7", default)["model"] == "default-model"
    assert resolve_routed_model(db_session, "knowledge_qa", "user:7", default)["adoption_id"] is None

    state = service.get_adoption_state()
    assert state["active"] is None
    assert state["history"][0]["adoption_id"] == adoption_id
    assert state["history"][0]["status"] == "rolled_back"
    assert state["rollback"]["available"] is False
    rollback_audits = db_session.query(AdminAuditLog).filter(
        AdminAuditLog.action == "experiment.routing_rollback",
    ).all()
    assert len(rollback_audits) == 1
    assert rollback_audits[0].operator_id == 4 and rollback_audits[0].operator_name == "ops-admin"
    rb_detail = json.loads(rollback_audits[0].detail)
    assert rb_detail["rolled_back_adoption_id"] == adoption_id
    assert rb_detail["restored"]["kind"] == "baseline"
    with pytest.raises(ExperimentError) as exc:
        service.rollback_adoption(operator=rollback_operator)
    assert exc.value.status_code == 409

    # 已回滚的实验胜者可再次显式采纳，生成新版本，旧版本及审计不丢失。
    readopted = service.adopt(exp["id"], confirm=True, operator=operator)
    assert readopted["unchanged"] is False
    new_id = readopted["adoption"]["adoption_id"]
    assert new_id > adoption_id
    assert readopted["adoption"]["status"] == "active"
    state = service.get_adoption_state()
    assert state["active"]["adoption_id"] == new_id
    assert [item["adoption_id"] for item in state["history"]] == [new_id, adoption_id]
    assert [item["status"] for item in state["history"]] == ["active", "rolled_back"]
    assert resolve_routed_model(db_session, "knowledge_qa", "user:7", default)["adoption_id"] == new_id


def test_adoption_supersedes_and_rolls_back_through_multiple_versions(db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "EXPERIMENT_TRAFFIC_ENABLED", False)
    sample = _seed_sample(db_session, "设备黑屏怎么办", "检查电源适配器并重启设备")
    db_session.commit()
    calls = []
    _install_provider(monkeypatch, calls)
    service = ExperimentService(db_session)
    operator = types.SimpleNamespace(id=1, username="admin")

    def _run(name, provider, model):
        exp = service.create(
            name=name, models=[{"model": model, "provider": provider}], sample_ids=[sample.id],
        )
        ran = service.run(exp["id"])
        assert ran["status"] == "completed" and ran["gate_passed"] is True, ran
        return ran

    exps = [
        _run("版本一", "fake-good", "slow-model"),
        _run("版本二", "fake-sched", "sched-model"),
        _run("版本三", "fake-half", "half-model"),
    ]
    adopted = []
    for exp in exps:
        result = service.adopt(exp["id"], confirm=True, operator=operator)
        assert result["unchanged"] is False
        adopted.append(result["adoption"])
    v1, v2, v3 = adopted
    assert v1["adoption_id"] < v2["adoption_id"] < v3["adoption_id"]
    assert v1["previous"]["kind"] == "baseline"
    assert v2["previous"]["kind"] == "adoption" and v2["previous"]["adoption_id"] == v1["adoption_id"]
    assert v3["previous"]["kind"] == "adoption" and v3["previous"]["adoption_id"] == v2["adoption_id"]

    state = service.get_adoption_state()
    assert state["active"]["adoption_id"] == v3["adoption_id"]
    by_id = {item["adoption_id"]: item for item in state["history"]}
    assert len(by_id) == 3
    assert by_id[v1["adoption_id"]]["status"] == "superseded"
    assert by_id[v2["adoption_id"]]["status"] == "superseded"
    assert by_id[v3["adoption_id"]]["status"] == "active"
    assert state["rollback"]["available"] is True
    assert state["rollback"]["target"]["adoption_id"] == v2["adoption_id"]
    assert state["rollback"]["target_kind"] == "adoption"

    default = {"model": "default-model", "provider": "mock"}

    def _routed():
        return resolve_routed_model(db_session, "knowledge_qa", "user:1", default)

    assert _routed()["model"] == "half-model" and _routed()["adoption_id"] == v3["adoption_id"]

    # 连续回滚：v3 → v2 → v1 → 基线，旧版本配置与快照一直保留。
    first = service.rollback_adoption(operator=operator)
    assert first["rolled_back"]["adoption_id"] == v3["adoption_id"]
    assert first["rolled_back"]["status"] == "rolled_back"
    assert first["active"]["adoption_id"] == v2["adoption_id"]
    assert first["active"]["status"] == "active" and first["active"]["ended_at"] is None
    assert first["restored"]["kind"] == "adoption"
    assert first["restored"]["adoption_id"] == v2["adoption_id"]
    assert first["rollback"]["target"]["adoption_id"] == v1["adoption_id"]
    assert _routed()["model"] == "sched-model" and _routed()["adoption_id"] == v2["adoption_id"]

    second = service.rollback_adoption(operator=operator)
    assert second["rolled_back"]["adoption_id"] == v2["adoption_id"]
    assert second["active"]["adoption_id"] == v1["adoption_id"]
    assert second["active"]["model"] == "slow-model"
    assert second["restored"]["kind"] == "adoption"
    assert second["restored"]["adoption_id"] == v1["adoption_id"]
    assert second["rollback"]["available"] is True
    assert second["rollback"]["target_kind"] == "baseline"
    assert second["rollback"]["target"] is None
    assert _routed()["model"] == "slow-model" and _routed()["adoption_id"] == v1["adoption_id"]

    third = service.rollback_adoption(operator=operator)
    assert third["rolled_back"]["adoption_id"] == v1["adoption_id"]
    assert third["active"] is None
    assert third["restored"]["kind"] == "baseline"
    assert third["restored"]["model"] == v1["previous"]["model"]
    assert third["rollback"] == {"available": False, "target": None, "target_kind": None}
    assert _routed()["model"] == "default-model" and _routed()["adoption_id"] is None

    state = service.get_adoption_state()
    assert state["active"] is None and len(state["history"]) == 3
    by_id = {item["adoption_id"]: item for item in state["history"]}
    assert all(by_id[a["adoption_id"]]["status"] == "rolled_back" for a in adopted)
    for a in adopted:
        assert by_id[a["adoption_id"]]["snapshot"]["kind"] == "experiment_winner"
        assert by_id[a["adoption_id"]]["snapshot"]["model"] == a["model"]
        assert by_id[a["adoption_id"]]["snapshot"]["provider"] == a["provider"]
    assert db_session.query(AdminAuditLog).filter(
        AdminAuditLog.action == "experiment.routing_adopt",
    ).count() == 3
    assert db_session.query(AdminAuditLog).filter(
        AdminAuditLog.action == "experiment.routing_rollback",
    ).count() == 3
    with pytest.raises(ExperimentError) as exc:
        service.rollback_adoption(operator=operator)
    assert exc.value.status_code == 409

    # 全部回滚后再次采纳版本二的胜者：生成新版本，历史与旧快照不丢失。
    readopted = service.adopt(exps[1]["id"], confirm=True, operator=operator)
    v4 = readopted["adoption"]
    assert readopted["unchanged"] is False and v4["adoption_id"] > v3["adoption_id"]
    assert v4["previous"]["kind"] == "baseline"
    assert _routed()["model"] == "sched-model" and _routed()["adoption_id"] == v4["adoption_id"]
    state = service.get_adoption_state()
    assert state["active"]["adoption_id"] == v4["adoption_id"]
    assert len(state["history"]) == 4
    assert state["history"][0]["adoption_id"] == v4["adoption_id"]
    assert {item["adoption_id"] for item in state["history"][1:]} == {
        v1["adoption_id"], v2["adoption_id"], v3["adoption_id"],
    }


def test_chat_service_default_route_follows_active_adoption_and_rollback(db_session, monkeypatch):
    """真实 ChatService.send_message/send_message_stream 路由解析随 active 采纳切换与回滚。"""
    import app.services.chat.chat_service as chat_module
    from app.core.config import settings
    from app.services.chat.chat_service import ChatService

    monkeypatch.setattr(settings, "EXPERIMENT_TRAFFIC_ENABLED", False)
    sample = _seed_sample(db_session, "设备黑屏怎么办", "检查电源适配器并重启设备")
    db_session.commit()
    exp_calls = []
    _install_provider(monkeypatch, exp_calls)
    service = ExperimentService(db_session)
    exp = service.create(
        name="聊天路由采纳",
        models=[{"model": "slow-model", "provider": "fake-good"}],
        sample_ids=[sample.id],
    )
    ran = service.run(exp["id"])
    assert ran["status"] == "completed" and ran["gate_passed"] is True

    seen = []

    class FakeChatProvider:
        def chat(self, messages):
            return "chat reply"

        def chat_stream(self, messages):
            yield "stream "
            yield "reply"

    class FakeAgent:
        SYSTEM_BASE = "test system prompt"

        def __init__(self, *args, **kwargs):
            self.references = None
            self.clarification_questions = None

        def enrich_messages(self, session_id, content, messages, resolved_analysis):
            return messages, None

    def fake_get_provider(cls, name, provider=None):
        seen.append((name, provider))
        return FakeChatProvider()

    monkeypatch.setattr(chat_module, "DiagnosticChatAgent", FakeAgent)
    monkeypatch.setattr(ChatService, "_get_provider", classmethod(fake_get_provider))
    monkeypatch.setattr(ChatService, "_record_token_usage", lambda self, *a, **k: None)
    monkeypatch.setattr(ChatService, "_auto_title", lambda self, *a, **k: None)
    monkeypatch.setattr(ChatService, "_record_retrieval_trace", lambda self, *a, **k: None)
    monkeypatch.setattr(ChatService, "_build_log_context", lambda self, *a, **k: None)
    chat = ChatService(db_session)
    session = chat.create_session(title="路由测试", user_id=7, model="legacy-default")
    operator = types.SimpleNamespace(id=1, username="admin")

    def _stream_done():
        lines = list(chat.send_message_stream(session.id, "设备黑屏怎么办", user_id=7))
        events = [json.loads(line[len("data: "):]) for line in lines if line.startswith("data: ")]
        return events[-1]

    # 无 active 采纳：普通默认聊天路由保持 legacy-default，不触发任何实验分流。
    baseline = chat.send_message(session.id, "设备黑屏怎么办", user_id=7)
    assert seen[-1] == ("legacy-default", None)
    assert baseline["model"] == "legacy-default" and baseline["reply"] == "chat reply"
    assert baseline["experiment_id"] is None and baseline["traffic_route"] == "no_eligible_experiment"

    adopted = service.adopt(exp["id"], confirm=True, operator=operator)
    adoption_id = adopted["adoption"]["adoption_id"]
    assert service.get(exp["id"])["traffic_enabled"] is False
    assert settings.EXPERIMENT_TRAFFIC_ENABLED is False

    # 采纳后：同步与流式默认聊天都真实以胜者的 (provider, model) 调 Provider。
    routed_reply = chat.send_message(session.id, "设备黑屏怎么办", user_id=7)
    assert seen[-1] == ("slow-model", "fake-good")
    assert routed_reply["model"] == "slow-model" and routed_reply["reply"] == "chat reply"
    assert routed_reply["experiment_id"] == exp["id"]
    assert routed_reply["traffic_route"] == "adopted_default"
    done = _stream_done()
    assert seen[-1] == ("slow-model", "fake-good")
    assert done["done"] is True and done["model"] == "slow-model"
    assert done["experiment_id"] == exp["id"] and done["traffic_route"] == "adopted_default"
    routed = resolve_routed_model(db_session, "knowledge_qa", "user:7", {"model": "legacy-default"})
    assert routed["adoption_id"] == adoption_id and routed["source"] == "adoption"

    # 回滚后：同步与流式默认聊天都恢复 legacy-default 的原注册表路由。
    service.rollback_adoption(operator=operator)
    restored = chat.send_message(session.id, "设备黑屏怎么办", user_id=7)
    assert seen[-1] == ("legacy-default", None)
    assert restored["model"] == "legacy-default" and restored["reply"] == "chat reply"
    assert restored["experiment_id"] is None and restored["traffic_route"] == "no_eligible_experiment"
    done = _stream_done()
    assert seen[-1] == ("legacy-default", None)
    assert done["done"] is True and done["model"] == "legacy-default"
    assert done["experiment_id"] is None and done["traffic_route"] == "no_eligible_experiment"
