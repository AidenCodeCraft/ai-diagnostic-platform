"""Admin 模型实验 API 集成测试：真实路由 + 内存库 + fake provider。"""

from __future__ import annotations

import json

import app.services.quality.experiment_service as experiment_module

BASE = "/api/v1/admin/experiments"
ANSWER = "检查电源适配器并重启设备"


class FakeProvider:
    def __init__(self, provider: str, model: str, seen: list[str] | None = None):
        self.provider = provider
        self.model = model
        self.prompts: list[str] = []
        self.seen = seen if seen is not None else self.prompts

    def chat(self, messages):
        assert len(messages) == 1 and messages[0]["role"] == "user"
        self.prompts.append(messages[0]["content"])
        if self.seen is not self.prompts:
            self.seen.append(messages[0]["content"])
        # 仅 (provider, model) 都透传到适配器时才能拿到模型专属回答；
        # 若 get_provider 仍按 provider 实例化，model 会退化成 "None"，断言会失败。
        if (self.provider, self.model) in {
            ("fake-api-fast", "good-model"),
            ("fake-api-fast", "good-model-2"),
        }:
            return ANSWER
        if (self.provider, self.model) == ("fake-api-fast", "bad-model"):
            return "错误答案"
        return "模型参数未透传时的错误回答"


def _seed(client):
    """在当前 client 使用的内存库中种入已审核/未审核样本，返回 (approved ids, pending id)。"""
    from app.database import session as session_module
    from app.models import GoldenSample

    db = session_module.create_session()
    try:
        s1 = GoldenSample(
            question="设备黑屏怎么办",
            expected_answer=ANSWER,
            expected_conclusion="answered",
            category="device",
            device_model="X1",
            status="approved",
        )
        s2 = GoldenSample(
            question="设备无法联网",
            expected_answer=ANSWER,
            expected_conclusion="answered",
            category="network",
            device_model="X1",
            status="approved",
        )
        pending = GoldenSample(question="待审核问题", expected_answer=ANSWER, status="pending")
        db.add_all([s1, s2, pending])
        db.commit()
        return [s1.id, s2.id], pending.id
    finally:
        db.close()


def test_experiments_api_lifecycle(client, admin_headers, monkeypatch):
    # 生命周期测试验证开启灰度后的行为：显式打开测试环境开关；默认拒绝另测。
    from app.core.config import settings

    monkeypatch.setattr(settings, "EXPERIMENT_TRAFFIC_ENABLED", True)
    approved_ids, pending_id = _seed(client)
    calls: list[tuple] = []
    prompts_seen: list[str] = []
    chat_models: list[tuple[str, str]] = []

    def fake_get_provider(provider=None, *, model=None):
        calls.append(("get_provider", provider, model))
        chat_models.append((str(provider), str(model)))
        return FakeProvider(str(provider), str(model), prompts_seen)

    monkeypatch.setattr(experiment_module, "get_provider", fake_get_provider)

    # 空列表
    r = client.get(BASE, headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"items": [], "total": 0}

    # 参数校验
    assert client.get(BASE, params={"status": "bogus"}, headers=admin_headers).status_code == 422
    assert client.post(BASE, json={}, headers=admin_headers).status_code == 422
    assert client.post(BASE, json={"name": "x", "models": []}, headers=admin_headers).status_code == 422
    assert client.post(BASE, json={"name": "x", "models": ["m"], "sample_count": 0}, headers=admin_headers).status_code == 422
    assert client.post(BASE, json={"name": "x", "models": ["m"], "sample_count": 21}, headers=admin_headers).status_code == 422
    # 指定未审核样本 / 不存在的样本都被拒绝
    assert client.post(BASE, json={"name": "x", "models": ["m"], "sample_ids": [pending_id]}, headers=admin_headers).status_code == 422
    assert client.post(BASE, json={"name": "x", "models": ["m"], "sample_ids": [999999]}, headers=admin_headers).status_code == 422
    # 不指定 sample_ids，默认取 approved 前 sample_count 个
    r = client.post(BASE, json={"name": "默认取样", "models": ["default-model"], "sample_count": 1}, headers=admin_headers)
    assert r.status_code == 201, r.text
    default_exp = r.json()
    assert default_exp["sample_ids"] == [approved_ids[0]]
    assert client.delete(f"{BASE}/{default_exp['id']}", headers=admin_headers).status_code == 204

    # 创建：models 兼容 variants 风格；指定 sample_ids 保留传入顺序
    body = {
        "name": "API 模型对比",
        "description": "集成测试",
        "variants": [
            {"model": "good-model", "provider": "fake-api-fast", "label": "快"},
            {"model": "bad-model", "provider": "fake-api-fast", "label": "差"},
        ],
        "sample_ids": [approved_ids[1], approved_ids[0]],
    }
    r = client.post(BASE, json=body, headers=admin_headers)
    assert r.status_code == 201, r.text
    created = r.json()
    exp_id = created["id"]
    assert created["name"] == "API 模型对比"
    assert created["status"] == "pending"
    assert created["sample_ids"] == [approved_ids[1], approved_ids[0]]
    assert created["total_samples"] == 2
    assert created["created_by"] is not None and created["created_by"] > 0
    assert created["traffic_enabled"] is False and created["traffic_state"] == "disabled"
    assert len(created["variants"]) == 2
    assert [v["status"] for v in created["variants"]] == ["pending", "pending"]
    assert [v["label"] for v in created["variants"]] == ["快", "差"]
    assert {v["prompt_version"] for v in created["variants"]} == {"v1"}
    assert all(v["results"] == [] for v in created["variants"])
    # 未指定 traffic_ratio 默认 100；默认门禁阈值来自服务默认
    assert created["traffic_ratio"] == 100
    assert created["gate_result"]["status"] == "not_run"
    assert created["gate_result"]["checks"] == []

    # 详情
    r = client.get(f"{BASE}/{exp_id}", headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == exp_id
    assert client.get(f"{BASE}/999999", headers=admin_headers).status_code == 404
    assert client.get(f"{BASE}/999999", headers=admin_headers).json()["detail"]

    # 运行：同步执行、每个样本调用一次 provider
    r = client.post(f"{BASE}/{exp_id}/run", json={}, headers=admin_headers)
    assert r.status_code == 200, r.text
    ran = r.json()
    assert ran["status"] == "completed"
    assert ran["started_at"] and ran["finished_at"]
    assert len([c for c in calls if c[0] == "get_provider"]) == 2
    # 同一个 provider 的两个不同 model 必须都显式透传到 get_provider(provider, model=...)。
    assert [c for c in calls if c[0] == "get_provider"] == [
        ("get_provider", "fake-api-fast", "good-model"),
        ("get_provider", "fake-api-fast", "bad-model"),
    ]
    assert chat_models == [("fake-api-fast", "good-model"), ("fake-api-fast", "bad-model")]
    by_label = {v["label"]: v for v in ran["variants"]}
    good = by_label["快"]
    bad = by_label["差"]
    assert good["status"] == "completed" and bad["status"] == "completed"
    assert good["metrics"]["pass_rate"] == 1.0
    assert good["passed_count"] == 2 and good["failed_count"] == 0 and good["error_count"] == 0
    assert bad["metrics"]["pass_rate"] == 0.0
    assert bad["failed_count"] == 2 and bad["error_count"] == 0
    assert [row["sample_id"] for row in good["results"]] == [approved_ids[1], approved_ids[0]]
    assert all(row["passed"] is True and row["error"] is None for row in good["results"])
    assert all(row["actual_answer"] == ANSWER for row in good["results"])
    assert all(isinstance(row["latency_ms"], (int, float)) for row in good["results"])
    # 发给模型的 prompt 只含问题与简洁回答要求，不得泄漏标准答案
    assert len(prompts_seen) == 4
    assert all(ANSWER not in prompt for prompt in prompts_seen)
    assert all("设备黑屏怎么办" in p or "设备无法联网" in p for p in prompts_seen)
    assert all("模型参数未透传时的错误回答" not in str(v["results"]) for v in ran["variants"])
    assert ran["gate_passed"] is True and ran["gate_result"]["status"] == "passed"
    assert ran["recommendation"]["model"] == "good-model"
    assert ran["recommendation"]["provider"] == "fake-api-fast"
    assert ran["recommendation"]["variant_id"] == good["id"]

    # 幂等：重复 run 不再调用 provider
    calls_before = list(calls)
    r = client.post(f"{BASE}/{exp_id}/run", headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["status"] == "completed"
    assert calls == calls_before

    # 列表按 status 过滤，含 variants 摘要但不含 results
    r = client.get(BASE, params={"status": "completed"}, headers=admin_headers)
    assert r.status_code == 200
    data = r.json()
    assert data["total"] == 1 and data["items"][0]["id"] == exp_id
    assert data["items"][0]["variants"] and "results" not in data["items"][0]["variants"][0]
    assert client.get(BASE, params={"status": "pending"}, headers=admin_headers).json()["total"] == 0

    # 灰度开关：门禁通过后 enabled=true 生效；停用后回 disabled
    r = client.post(f"{BASE}/{exp_id}/traffic", json={"enabled": True}, headers=admin_headers)
    assert r.status_code == 200, r.text
    on = r.json()
    assert on["traffic_enabled"] is True and on["traffic_effective"] is True
    assert on["traffic_state"] == "active"
    assert client.post(f"{BASE}/{exp_id}/traffic", json={"enabled": "yes"}, headers=admin_headers).status_code == 422
    r = client.post(f"{BASE}/{exp_id}/traffic", json={"enabled": False}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["traffic_enabled"] is False
    assert r.json()["traffic_state"] == "disabled"

    # 删除：204，随后 404；variant 一并清理
    r = client.delete(f"{BASE}/{exp_id}", headers=admin_headers)
    assert r.status_code == 204
    assert client.get(f"{BASE}/{exp_id}", headers=admin_headers).status_code == 404
    assert client.get(BASE, headers=admin_headers).json()["total"] == 0


def test_experiments_api_gate_failure_blocks_traffic(client, admin_headers, monkeypatch):
    approved_ids, _ = _seed(client)
    monkeypatch.setattr(
        experiment_module,
        "get_provider",
        lambda provider=None, *, model=None: FakeProvider(str(provider), str(model)),
    )
    r = client.post(
        BASE,
        json={
            "name": "门禁失败",
            "variants": [{"model": "bad-model", "provider": "fake-api-bad"}],
            "sample_ids": [approved_ids[0]],
        },
        headers=admin_headers,
    )
    assert r.status_code == 201, r.text
    exp_id = r.json()["id"]
    r = client.post(f"{BASE}/{exp_id}/run", headers=admin_headers)
    assert r.status_code == 200
    run = r.json()
    assert run["status"] == "completed"
    assert run["gate_passed"] is False and run["gate_result"]["status"] == "failed"
    assert run["gate_reason"]
    r = client.post(f"{BASE}/{exp_id}/traffic", json={"enabled": True}, headers=admin_headers)
    assert r.status_code == 409
    assert r.json()["detail"]
    detail = client.get(f"{BASE}/{exp_id}", headers=admin_headers).json()
    assert detail["traffic_enabled"] is False and detail["traffic_state"] == "disabled"


def test_experiments_api_prompt_version_validation(client, admin_headers, monkeypatch):
    approved_ids, _ = _seed(client)

    def fake_get_provider(provider=None, *, model=None):
        return FakeProvider(str(provider), str(model))

    monkeypatch.setattr(experiment_module, "get_provider", fake_get_provider)

    # 默认版本与大小写不同的当前版本归一为 v1，并允许创建/运行。
    r = client.post(
        BASE,
        json={
            "name": "版本归一",
            "variants": [
                {"model": "good-model", "provider": "fake-api-fast"},
                {"model": "good-model", "provider": "fake-api-fast", "prompt_version": "V1"},
            ],
            "sample_ids": [approved_ids[0]],
        },
        headers=admin_headers,
    )
    assert r.status_code == 201, r.text
    created = r.json()
    assert len(created["variants"]) == 1
    assert created["variants"][0]["prompt_version"] == "v1"
    ran = client.post(f"{BASE}/{created['id']}/run", headers=admin_headers)
    assert ran.status_code == 200, ran.text
    assert ran.json()["variants"][0]["status"] == "completed"
    assert ran.json()["variants"][0]["metrics"]["pass_rate"] == 1.0

    # 请求未提供模板的版本现在被明确拒绝，不能带两个同 prompt_version 的重复变体静默运行。
    for payload in (
        {"name": "x", "models": ["good-model"], "prompt_version": "v2", "sample_ids": [approved_ids[0]]},
        {
            "name": "x",
            "variants": [
                {"model": "good-model", "prompt_version": "v1"},
                {"model": "good-model", "prompt_version": "v2"},
            ],
            "sample_ids": [approved_ids[0]],
        },
        {
            "name": "x",
            "variants": [{"model": "good-model", "prompt_version": "v2"}],
            "prompt_version": "v1",
            "sample_ids": [approved_ids[0]],
        },
    ):
        r = client.post(BASE, json=payload, headers=admin_headers)
        assert r.status_code == 422, r.text
        assert "v2" in r.text


def test_experiments_api_requires_admin(anon_client, client, engineer_headers):
    # 未登录 → 401
    r = anon_client.get(BASE)
    assert r.status_code == 401
    assert anon_client.post(BASE, json={"name": "x", "models": ["m"]}).status_code == 401
    # 普通工程师（非 admin/developer）→ 403
    r = client.get(BASE, headers=engineer_headers)
    assert r.status_code == 403
    assert client.post(BASE, json={"name": "x", "models": ["m"]}, headers=engineer_headers).status_code == 403


# ---------------------------------------------------------------------------
# P2：默认流量关闭 / 显式采纳为默认 / 版本回滚 / 审计
# ---------------------------------------------------------------------------


def _audit_items(client, admin_headers, action: str):
    r = client.get(
        "/api/v1/admin/audit-logs",
        params={"action": action, "page_size": 100},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_experiment_adoption_api_default_traffic_off_and_rollback(
    client, admin_headers, anon_client, engineer_headers, monkeypatch,
):
    from app.core.config import settings
    from app.database import session as session_module
    from app.services.quality.experiment_service import resolve_routed_model

    monkeypatch.setattr(settings, "EXPERIMENT_TRAFFIC_ENABLED", False)
    approved_ids, _ = _seed(client)
    calls: list[tuple[str, str]] = []

    def fake_get_provider(provider=None, *, model=None):
        calls.append((str(provider), str(model)))
        return FakeProvider(str(provider), str(model))

    monkeypatch.setattr(experiment_module, "get_provider", fake_get_provider)

    current_url = f"{BASE}/adoptions/current"
    rollback_url = f"{BASE}/adoptions/rollback"
    default = {"model": "default-model", "provider": "mock"}

    def _routed():
        db = session_module.create_session()
        try:
            return resolve_routed_model(db, "knowledge_qa", "user:7", default)
        finally:
            db.close()

    # 初始状态：无 active、无可回滚、流量不可用且有明确原因。
    r = client.get(current_url, headers=admin_headers)
    assert r.status_code == 200, r.text
    initial = r.json()
    assert initial["active"] is None
    assert initial["history"] == []
    assert initial["rollback"] == {"available": False, "target": None, "target_kind": None}
    assert initial["traffic"]["available"] is False
    assert initial["traffic"]["env_switch"] == "EXPERIMENT_TRAFFIC_ENABLED"
    assert "EXPERIMENT_TRAFFIC_ENABLED=false" in initial["traffic"]["reason"]
    assert initial["adoptable"] == []

    # 未登录 401；普通工程师 403（读、采纳、回滚均拒绝）。
    assert anon_client.get(current_url).status_code == 401
    assert anon_client.post(f"{BASE}/1/adopt", json={"confirm": True}).status_code == 401
    assert anon_client.post(rollback_url, json={}).status_code == 401
    assert client.get(current_url, headers=engineer_headers).status_code == 403
    assert client.post(
        f"{BASE}/1/adopt", json={"confirm": True}, headers=engineer_headers,
    ).status_code == 403
    assert client.post(rollback_url, json={}, headers=engineer_headers).status_code == 403

    # 离线实验：创建、运行、结果/指标查看与对比完全可用。
    r = client.post(
        BASE,
        json={
            "name": "离线对比",
            "variants": [
                {"model": "good-model", "provider": "fake-api-fast", "label": "胜者"},
                {"model": "bad-model", "provider": "fake-api-fast", "label": "落选"},
            ],
            "sample_ids": approved_ids,
        },
        headers=admin_headers,
    )
    assert r.status_code == 201, r.text
    exp_id = r.json()["id"]
    r = client.post(f"{BASE}/{exp_id}/run", headers=admin_headers)
    assert r.status_code == 200, r.text
    ran = r.json()
    assert ran["status"] == "completed" and ran["gate_passed"] is True
    assert ran["traffic_enabled"] is False
    assert ran["traffic_available"] is False
    assert ran["traffic_effective"] is False
    assert ran["traffic_state"] == "disabled"
    assert ran["traffic_env_switch"] == "EXPERIMENT_TRAFFIC_ENABLED"
    assert "EXPERIMENT_TRAFFIC_ENABLED=false" in ran["traffic_blocked_reason"]
    by_label = {v["label"]: v for v in ran["variants"]}
    good = by_label["胜者"]
    bad = by_label["落选"]
    assert good["metrics"]["pass_rate"] == 1.0 and len(good["results"]) == 2
    assert bad["metrics"]["pass_rate"] == 0.0 and len(bad["results"]) == 2
    winner_variant_id = good["id"]
    assert ran["recommendation"]["variant_id"] == winner_variant_id
    assert ran["recommendation"]["model"] == "good-model"
    detail = client.get(f"{BASE}/{exp_id}", headers=admin_headers).json()
    assert detail["variants"][0]["results"] == good["results"]
    assert detail["traffic_state"] == "disabled" and detail["traffic_effective"] is False

    # 未完成实验与门禁失败实验。
    r = client.post(
        BASE,
        json={
            "name": "未完成",
            "variants": [{"model": "good-model", "provider": "fake-api-fast"}],
            "sample_ids": [approved_ids[0]],
        },
        headers=admin_headers,
    )
    assert r.status_code == 201, r.text
    pending_id = r.json()["id"]
    r = client.post(
        BASE,
        json={
            "name": "门禁失败",
            "variants": [{"model": "bad-model", "provider": "fake-api-fast"}],
            "sample_ids": [approved_ids[0]],
        },
        headers=admin_headers,
    )
    assert r.status_code == 201, r.text
    failed_id = r.json()["id"]
    failed_run = client.post(f"{BASE}/{failed_id}/run", headers=admin_headers)
    assert failed_run.status_code == 200
    assert failed_run.json()["gate_passed"] is False

    # 默认部署下管理员也无法开启实验自动线上分流：409 + 业务原因，数据与路由均不生效。
    r = client.post(f"{BASE}/{exp_id}/traffic", json={"enabled": True}, headers=admin_headers)
    assert r.status_code == 409, r.text
    assert "EXPERIMENT_TRAFFIC_ENABLED=false" in r.json()["detail"]
    detail = client.get(f"{BASE}/{exp_id}", headers=admin_headers).json()
    assert detail["traffic_enabled"] is False
    assert detail["traffic_state"] == "disabled" and detail["traffic_effective"] is False
    assert _routed()["model"] == "default-model" and _routed()["adoption_id"] is None

    # 采纳校验：显式 confirm=true（严格布尔）；非法实验/未完成/门禁失败/非胜者均拒绝且零写入。
    for payload in ({}, {"confirm": False}, {"confirm": "true"}, {"confirm": 1}):
        r = client.post(f"{BASE}/{exp_id}/adopt", json=payload, headers=admin_headers)
        assert r.status_code == 400, r.text
    assert client.post(
        f"{BASE}/{pending_id}/adopt", json={"confirm": True}, headers=admin_headers,
    ).status_code == 409
    assert client.post(
        f"{BASE}/{failed_id}/adopt", json={"confirm": True}, headers=admin_headers,
    ).status_code == 409
    assert client.post(
        f"{BASE}/999999/adopt", json={"confirm": True}, headers=admin_headers,
    ).status_code == 404
    assert client.post(
        f"{BASE}/{exp_id}/adopt",
        json={"confirm": True, "variant_id": bad["id"]},
        headers=admin_headers,
    ).status_code == 409
    assert client.post(
        f"{BASE}/{exp_id}/adopt",
        json={"confirm": True, "note": "x" * 501},
        headers=admin_headers,
    ).status_code == 422
    assert client.get(current_url, headers=admin_headers).json()["active"] is None
    assert _audit_items(client, admin_headers, "experiment.routing_adopt") == []
    assert _audit_items(client, admin_headers, "experiment.routing_rollback") == []
    assert _routed()["model"] == "default-model" and _routed()["adoption_id"] is None

    # 管理员显式采纳离线评估的胜者：默认路由立即生效，但不开启在线实验分流。
    r = client.post(
        f"{BASE}/{exp_id}/adopt",
        json={"confirm": True, "variant_id": winner_variant_id, "note": "离线评估通过"},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    adopted = r.json()
    assert adopted["unchanged"] is False
    active = adopted["active"]
    adoption_id = active["adoption_id"]
    assert adopted["adoption"] == active
    assert active["status"] == "active" and active["version"] == adoption_id
    assert active["experiment_id"] == exp_id and active["variant_id"] == winner_variant_id
    assert active["provider"] == "fake-api-fast" and active["model"] == "good-model"
    assert active["prompt_version"] == "v1" and active["scene"] == "knowledge_qa"
    assert active["adopted_by"]["username"] == "admin" and active["adopted_at"]
    assert active["ended_at"] is None and active["ended_by"] is None
    assert active["note"] == "离线评估通过"
    assert active["previous"]["kind"] == "baseline"
    assert "model" in active["previous"] and "provider" in active["previous"]
    snapshot = active["snapshot"]
    assert snapshot["adoption_id"] == adoption_id
    assert snapshot["kind"] == "experiment_winner"
    assert snapshot["experiment_id"] == exp_id and snapshot["variant_id"] == winner_variant_id
    assert snapshot["provider"] == "fake-api-fast" and snapshot["model"] == "good-model"
    assert snapshot["gate_passed"] is True and snapshot["pass_rate"] == 1.0
    assert snapshot["traffic_enabled_at_adoption"] is False
    assert snapshot["traffic_available_at_adoption"] is False

    detail = client.get(f"{BASE}/{exp_id}", headers=admin_headers).json()
    assert detail["traffic_enabled"] is False
    assert detail["traffic_state"] == "disabled" and detail["traffic_effective"] is False
    assert settings.EXPERIMENT_TRAFFIC_ENABLED is False
    assert client.post(
        f"{BASE}/{exp_id}/traffic", json={"enabled": True}, headers=admin_headers,
    ).status_code == 409

    routed = _routed()
    assert routed == {
        "model": "good-model",
        "provider": "fake-api-fast",
        "experiment_id": exp_id,
        "variant_id": winner_variant_id,
        "adoption_id": adoption_id,
        "source": "adoption",
        "reason": "adopted_default",
    }

    state = client.get(current_url, headers=admin_headers).json()
    assert state["active"]["adoption_id"] == adoption_id
    assert state["rollback"]["available"] is True
    assert state["rollback"]["target_kind"] == "baseline" and state["rollback"]["target"] is None
    assert [item["experiment_id"] for item in state["adoptable"]] == [exp_id]
    assert state["adoptable"][0]["is_active"] is True
    assert [item["adoption_id"] for item in state["history"]] == [adoption_id]

    # 审计：操作者、目标、快照与时间真实落库并可经管理审计 API 查询。
    audit_items = _audit_items(client, admin_headers, "experiment.routing_adopt")
    assert len(audit_items) == 1
    audit = audit_items[0]
    assert audit["operator_name"] == "admin"
    assert audit["target_type"] == "model_experiment" and audit["target_id"] == str(exp_id)
    assert audit["created_at"]
    audit_detail = json.loads(audit["detail"])
    assert audit_detail["adoption_id"] == adoption_id
    assert audit_detail["experiment_id"] == exp_id and audit_detail["variant_id"] == winner_variant_id
    assert audit_detail["provider"] == "fake-api-fast" and audit_detail["model"] == "good-model"
    assert audit_detail["previous"]["kind"] == "baseline"
    assert audit_detail["traffic_enabled_at_adoption"] is False
    assert "api_key" not in audit["detail"].lower() and "secret" not in audit["detail"].lower()

    # 重复采纳同一胜者：幂等，不新增版本、不改审计。
    r = client.post(f"{BASE}/{exp_id}/adopt", json={"confirm": True}, headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["unchanged"] is True
    assert r.json()["active"]["adoption_id"] == adoption_id
    assert len(_audit_items(client, admin_headers, "experiment.routing_adopt")) == 1
    assert len(client.get(current_url, headers=admin_headers).json()["history"]) == 1

    # 一键回滚：恢复采纳前默认，记录操作者/时间/审计，默认解析回落。
    r = client.post(rollback_url, json={}, headers=admin_headers)
    assert r.status_code == 200, r.text
    rolled = r.json()
    assert rolled["rolled_back"]["adoption_id"] == adoption_id
    assert rolled["rolled_back"]["status"] == "rolled_back"
    assert rolled["rolled_back"]["ended_by"]["username"] == "admin"
    assert rolled["rolled_back"]["ended_at"]
    assert rolled["active"] is None
    assert rolled["restored"]["kind"] == "baseline"
    assert rolled["restored"]["adoption_id"] is None
    assert rolled["restored"]["model"] == active["previous"]["model"]
    assert rolled["restored"]["provider"] == active["previous"]["provider"]
    assert rolled["rollback"] == {"available": False, "target": None, "target_kind": None}
    routed = _routed()
    assert routed["model"] == "default-model" and routed["provider"] == "mock"
    assert routed["adoption_id"] is None and routed["source"] == "default"
    state = client.get(current_url, headers=admin_headers).json()
    assert state["active"] is None
    assert state["history"][0]["adoption_id"] == adoption_id
    assert state["history"][0]["status"] == "rolled_back"
    assert state["rollback"]["available"] is False
    rollback_items = _audit_items(client, admin_headers, "experiment.routing_rollback")
    assert len(rollback_items) == 1
    assert rollback_items[0]["operator_name"] == "admin"
    rb_detail = json.loads(rollback_items[0]["detail"])
    assert rb_detail["rolled_back_adoption_id"] == adoption_id
    assert rb_detail["experiment_id"] == exp_id
    assert rb_detail["restored"]["kind"] == "baseline"
    # 已回滚后再回滚：明确冲突 409。
    assert client.post(rollback_url, json={}, headers=admin_headers).status_code == 409
    assert len(_audit_items(client, admin_headers, "experiment.routing_rollback")) == 1


def test_experiment_adoption_api_versions_multi_rollback_and_audit(
    client, admin_headers, monkeypatch,
):
    from app.core.config import settings
    from app.database import session as session_module
    from app.services.quality.experiment_service import resolve_routed_model

    monkeypatch.setattr(settings, "EXPERIMENT_TRAFFIC_ENABLED", False)
    approved_ids, _ = _seed(client)
    monkeypatch.setattr(
        experiment_module,
        "get_provider",
        lambda provider=None, *, model=None: FakeProvider(str(provider), str(model)),
    )

    current_url = f"{BASE}/adoptions/current"
    rollback_url = f"{BASE}/adoptions/rollback"

    def _adopt(exp_id):
        r = client.post(f"{BASE}/{exp_id}/adopt", json={"confirm": True}, headers=admin_headers)
        assert r.status_code == 200, r.text
        return r.json()

    def _routed():
        db = session_module.create_session()
        try:
            return resolve_routed_model(
                db, "knowledge_qa", "user:7", {"model": "default-model", "provider": "mock"},
            )
        finally:
            db.close()

    def _run(name, model):
        r = client.post(
            BASE,
            json={
                "name": name,
                "variants": [{"model": model, "provider": "fake-api-fast"}],
                "sample_ids": [approved_ids[0]],
            },
            headers=admin_headers,
        )
        assert r.status_code == 201, r.text
        exp_id = r.json()["id"]
        ran = client.post(f"{BASE}/{exp_id}/run", headers=admin_headers)
        assert ran.status_code == 200 and ran.json()["gate_passed"] is True, ran.text
        return exp_id, ran.json()["variants"][0]["id"]

    exp_a, variant_a = _run("版本A", "good-model")
    exp_b, variant_b = _run("版本B", "good-model-2")

    first = _adopt(exp_a)
    a1 = first["active"]
    assert first["unchanged"] is False and a1["previous"]["kind"] == "baseline"
    second = _adopt(exp_b)
    b1 = second["active"]
    assert second["unchanged"] is False
    assert b1["adoption_id"] > a1["adoption_id"]
    assert b1["previous"]["kind"] == "adoption"
    assert b1["previous"]["adoption_id"] == a1["adoption_id"]
    assert b1["previous"]["model"] == "good-model"
    assert b1["provider"] == "fake-api-fast" and b1["model"] == "good-model-2"
    assert b1["variant_id"] == variant_b

    state = client.get(current_url, headers=admin_headers).json()
    assert state["active"]["adoption_id"] == b1["adoption_id"]
    assert [item["adoption_id"] for item in state["history"]] == [
        b1["adoption_id"], a1["adoption_id"],
    ]
    assert [item["status"] for item in state["history"]] == ["active", "superseded"]
    assert state["rollback"]["available"] is True
    assert state["rollback"]["target_kind"] == "adoption"
    assert state["rollback"]["target"]["adoption_id"] == a1["adoption_id"]
    routed = _routed()
    assert routed["model"] == "good-model-2" and routed["adoption_id"] == b1["adoption_id"]
    assert routed["experiment_id"] == exp_b and routed["variant_id"] == variant_b
    assert routed["source"] == "adoption"

    # 连续回滚：B → A → 采纳前基线；旧版本配置与快照不丢失。
    r = client.post(rollback_url, headers=admin_headers)  # body 可省略
    assert r.status_code == 200, r.text
    first_rollback = r.json()
    assert first_rollback["rolled_back"]["adoption_id"] == b1["adoption_id"]
    assert first_rollback["rolled_back"]["status"] == "rolled_back"
    assert first_rollback["active"]["adoption_id"] == a1["adoption_id"]
    assert first_rollback["active"]["status"] == "active"
    assert first_rollback["active"]["ended_at"] is None
    assert first_rollback["restored"]["kind"] == "adoption"
    assert first_rollback["restored"]["adoption_id"] == a1["adoption_id"]
    assert first_rollback["rollback"]["target_kind"] == "baseline"
    routed = _routed()
    assert routed["model"] == "good-model" and routed["adoption_id"] == a1["adoption_id"]
    assert routed["experiment_id"] == exp_a and routed["variant_id"] == variant_a

    r = client.post(rollback_url, json={}, headers=admin_headers)
    assert r.status_code == 200, r.text
    second_rollback = r.json()
    assert second_rollback["rolled_back"]["adoption_id"] == a1["adoption_id"]
    assert second_rollback["active"] is None
    assert second_rollback["restored"]["kind"] == "baseline"
    assert second_rollback["restored"]["model"] == a1["previous"]["model"]
    assert second_rollback["rollback"]["available"] is False
    routed = _routed()
    assert routed["model"] == "default-model" and routed["adoption_id"] is None
    assert routed["source"] == "default"

    state = client.get(current_url, headers=admin_headers).json()
    assert state["active"] is None
    assert len(state["history"]) == 2
    by_id = {item["adoption_id"]: item for item in state["history"]}
    assert by_id[a1["adoption_id"]]["status"] == "rolled_back"
    assert by_id[b1["adoption_id"]]["status"] == "rolled_back"
    assert by_id[a1["adoption_id"]]["snapshot"]["model"] == "good-model"
    assert by_id[a1["adoption_id"]]["snapshot"]["provider"] == "fake-api-fast"
    assert by_id[a1["adoption_id"]]["snapshot"]["adoption_id"] == a1["adoption_id"]
    assert by_id[b1["adoption_id"]]["snapshot"]["model"] == "good-model-2"
    assert by_id[b1["adoption_id"]]["snapshot"]["adoption_id"] == b1["adoption_id"]
    assert client.post(rollback_url, json={}, headers=admin_headers).status_code == 409

    # 已回滚的胜者可再次显式采纳，生成新版本且保留旧版本历史与审计。
    again_a = _adopt(exp_a)
    a2 = again_a["active"]
    assert again_a["unchanged"] is False and a2["adoption_id"] > b1["adoption_id"]
    assert a2["previous"]["kind"] == "baseline"
    again_b = _adopt(exp_b)
    b2 = again_b["active"]
    assert again_b["unchanged"] is False and b2["adoption_id"] > a2["adoption_id"]
    assert b2["previous"]["kind"] == "adoption"
    assert b2["previous"]["adoption_id"] == a2["adoption_id"]
    state = client.get(current_url, headers=admin_headers).json()
    assert [item["adoption_id"] for item in state["history"]] == [
        b2["adoption_id"], a2["adoption_id"], b1["adoption_id"], a1["adoption_id"],
    ]
    assert [item["status"] for item in state["history"]] == [
        "active", "superseded", "rolled_back", "rolled_back",
    ]
    assert _routed()["model"] == "good-model-2" and _routed()["adoption_id"] == b2["adoption_id"]

    # 回滚恢复上一个 active 默认（A 的新版本），再回滚到基线；历史一个不丢。
    r = client.post(rollback_url, json={}, headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["active"]["adoption_id"] == a2["adoption_id"]
    assert r.json()["rollback"]["target_kind"] == "baseline"
    assert _routed()["model"] == "good-model" and _routed()["adoption_id"] == a2["adoption_id"]
    r = client.post(rollback_url, json={}, headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["active"] is None
    assert _routed()["model"] == "default-model"
    state = client.get(current_url, headers=admin_headers).json()
    assert state["active"] is None and len(state["history"]) == 4
    assert {item["status"] for item in state["history"]} == {"rolled_back"}
    assert {item["snapshot"]["model"] for item in state["history"]} == {
        "good-model", "good-model-2",
    }

    adopt_audits = _audit_items(client, admin_headers, "experiment.routing_adopt")
    rollback_audits = _audit_items(client, admin_headers, "experiment.routing_rollback")
    assert len(adopt_audits) == 4 and len(rollback_audits) == 4
    assert {item["operator_name"] for item in adopt_audits} == {"admin"}
    assert {item["operator_name"] for item in rollback_audits} == {"admin"}
    adopt_details = {json.loads(item["detail"])["adoption_id"]: json.loads(item["detail"])
                     for item in adopt_audits}
    assert set(adopt_details) == {
        a1["adoption_id"], b1["adoption_id"], a2["adoption_id"], b2["adoption_id"],
    }
    assert adopt_details[b1["adoption_id"]]["previous"]["adoption_id"] == a1["adoption_id"]
    assert adopt_details[a2["adoption_id"]]["previous"]["kind"] == "baseline"
    assert adopt_details[b2["adoption_id"]]["previous"]["adoption_id"] == a2["adoption_id"]
    rollback_details = {json.loads(item["detail"])["rolled_back_adoption_id"]:
                        json.loads(item["detail"]) for item in rollback_audits}
    assert set(rollback_details) == {
        a1["adoption_id"], b1["adoption_id"], a2["adoption_id"], b2["adoption_id"],
    }
    assert rollback_details[b1["adoption_id"]]["restored"]["adoption_id"] == a1["adoption_id"]
    assert rollback_details[a1["adoption_id"]]["restored"]["kind"] == "baseline"
    assert rollback_details[b2["adoption_id"]]["restored"]["adoption_id"] == a2["adoption_id"]
    assert rollback_details[a2["adoption_id"]]["restored"]["kind"] == "baseline"
