"""黄金集导出增强测试：旧语义兼容 + JSONL/CSV/JSON 筛选、抽样、trace/review_chain。"""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime

BASE = "/api/v1/quality/golden-samples/export"


def _seed(client):
    """在当前 client 使用的内存库中种入 4 条样本（3 approved + 1 pending）与 2 条轨迹。"""
    from app.database import session as session_module
    from app.models import GoldenSample, RetrievalTrace

    db = session_module.create_session()
    try:
        t1 = RetrievalTrace(
            question="设备黑屏怎么办",
            conclusion="answered",
            kb_candidates={"candidates": [{"doc_id": 1, "section": "开机异常排查"}]},
            log_patterns={"patterns": [{"pattern": "ERROR"}]},
            timings={"total_ms": 12},
            pipeline_version="pipe-t1",
            kb_version="kb-t1",
            prompt_version="prompt-t1",
            created_at=datetime(2026, 1, 2, 3, 4, 5),
        )
        t2 = RetrievalTrace(
            question="待审核问题",
            conclusion="no_kb_entry",
            kb_candidates={"candidates": []},
            log_patterns={"patterns": []},
            timings={"total_ms": 3},
            pipeline_version="pipe-t2",
            kb_version="kb-t2",
            prompt_version="prompt-t2",
        )
        db.add_all([t1, t2])
        db.flush()
        s1 = GoldenSample(
            question="设备黑屏怎么办",
            expected_answer="检查电源适配器并重启设备",
            expected_conclusion="answered",
            category="device",
            device_model="X1",
            status="approved",
            source_type="feedback",
            source_feedback_id=501,
            note="备注一",
            trace_id=t1.id,
            pipeline_version="pipe-t1",
            kb_version="kb-t1",
            prompt_version="prompt-t1",
            replay_snapshot_ref="snap/1.json",
            sample_version=2,
            review_chain=[{"action": "approve", "actor": "admin"}],
            slots={"device": "X1"},
            kb_expected=[{"doc_id": 1, "section": "开机异常排查"}],
        )
        s2 = GoldenSample(
            question="设备无法联网",
            expected_answer="检查网络连接并重启路由器",
            expected_conclusion="answered",
            category="network",
            device_model="X2",
            status="approved",
            source_type="manual",
            note="备注二",
        )
        s3 = GoldenSample(
            question="待审核问题",
            expected_answer="待审核标准答案",
            expected_conclusion="answered",
            category="device",
            device_model="X1",
            status="pending",
            source_type="feedback",
            source_feedback_id=777,
            trace_id=t2.id,
            review_chain=[{"action": "submit", "actor": "engineer"}],
        )
        s4 = GoldenSample(
            question="设备发热怎么办",
            expected_answer="检查散热并清理灰尘",
            expected_conclusion="partially_answered",
            category="device",
            device_model="X1",
            status="approved",
            source_type="manual",
        )
        db.add_all([s1, s2, s3, s4])
        db.commit()
        return {
            "s1": s1.id, "s2": s2.id, "s3": s3.id, "s4": s4.id,
            "t1": t1.id, "t2": t2.id,
        }
    finally:
        db.close()


def test_export_legacy_semantics_preserved(client, admin_headers):
    ids = _seed(client)
    approved = [ids["s1"], ids["s2"], ids["s4"]]

    # 默认 jsonl：approved only，带标准答案、附件头；新增 sample_id/状态/来源等字段
    r = client.get(BASE, headers=admin_headers)
    assert r.status_code == 200, r.text
    assert "attachment" in r.headers["content-disposition"]
    assert "golden_samples.jsonl" in r.headers["content-disposition"]
    rows = [json.loads(line) for line in r.text.strip().splitlines()]
    assert [row["id"] for row in rows] == approved
    assert [row["sample_id"] for row in rows] == approved
    assert all(row["status"] == "approved" for row in rows)
    assert all(row["expected_answer"] for row in rows)
    # 旧字段仍在（旧导出脚本按 id/question/expected_answer/trace_id 等消费）
    for key in ("id", "question", "expected_answer", "expected_conclusion", "category",
                "device_model", "replay_snapshot_ref", "sample_version", "trace_id",
                "pipeline_version", "kb_version", "prompt_version", "slots",
                "kb_expected", "log_expected"):
        assert key in rows[0]
    assert rows[0]["review_chain"] == [{"action": "approve", "actor": "admin"}]
    assert rows[0]["source_type"] == "feedback" and rows[0]["source_feedback_id"] == 501
    assert "trace" not in rows[0]  # include_trace 默认 false

    # include_answer=false 兼容：标准答案隐藏
    r = client.get(BASE, params={"format": "jsonl", "include_answer": "false"}, headers=admin_headers)
    rows = [json.loads(line) for line in r.text.strip().splitlines()]
    assert [row["id"] for row in rows] == approved
    assert all(row["expected_answer"] is None for row in rows)
    assert all(row["expected_conclusion"] == "answered" for row in rows if row["id"] != ids["s4"])

    # format=json 旧调用（不带增强参数）继续返回裸列表
    r = client.get(BASE, params={"format": "json", "include_answer": "false"}, headers=admin_headers)
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    assert [row["id"] for row in data] == approved
    assert all(row["expected_answer"] is None for row in data)
    assert "review_chain" not in data[0]  # 旧裸列表结构不变

    # md 旧格式仍是表格（md/markdown 都支持）
    for fmt in ("md", "markdown"):
        r = client.get(BASE, params={"format": fmt}, headers=admin_headers)
        assert r.status_code == 200
        assert "text/markdown" in r.headers["content-type"]
        lines = r.text.strip().splitlines()
        assert lines[0] == "| # | 问题 | 标准答案 | 期望结论 | 类别 |"
        assert len(lines) == 2 + len(approved)
        assert "设备黑屏怎么办" in r.text
    r = client.get(BASE, params={"format": "md", "include_answer": "false"}, headers=admin_headers)
    assert r.text.splitlines()[0] == "| # | 问题 | 期望结论 | 类别 |"


def test_export_jsonl_filters_trace_and_review_chain(client, admin_headers):
    ids = _seed(client)
    # status=all + category/device_model 精确筛选；include_trace=true 才带 trace
    r = client.get(
        BASE,
        params={
            "format": "jsonl", "status": "all", "category": "device",
            "device_model": "X1", "include_trace": "true",
        },
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    rows = {row["sample_id"]: row for row in map(json.loads, r.text.strip().splitlines())}
    assert list(rows) == [ids["s1"], ids["s3"], ids["s4"]]
    assert rows[ids["s3"]]["status"] == "pending"
    s1 = rows[ids["s1"]]
    assert s1["sample_version"] == 2
    assert s1["expected_answer"] == "检查电源适配器并重启设备"
    assert s1["expected_conclusion"] == "answered"
    assert s1["source_type"] == "feedback" and s1["source_feedback_id"] == 501
    assert s1["note"] == "备注一" and s1["replay_snapshot_ref"] == "snap/1.json"
    assert s1["review_chain"] == [{"action": "approve", "actor": "admin"}]
    trace = s1["trace"]
    assert set(trace) == {
        "id", "conclusion", "kb_candidates", "log_patterns", "timings",
        "pipeline_version", "kb_version", "prompt_version", "created_at",
    }
    assert trace["id"] == ids["t1"]
    assert trace["conclusion"] == "answered"
    assert trace["kb_candidates"] == {"candidates": [{"doc_id": 1, "section": "开机异常排查"}]}
    assert trace["log_patterns"] == {"patterns": [{"pattern": "ERROR"}]}
    assert trace["timings"] == {"total_ms": 12}
    assert trace["pipeline_version"] == "pipe-t1"
    assert trace["created_at"] == "2026-01-02T03:04:05"
    # 不带 session_id/message_id/log_id/log_blocks/question 等内部字段
    assert not ({"session_id", "message_id", "log_id", "log_blocks", "question"} & set(trace))
    # s4 没有 trace_id → trace 为 null
    assert rows[ids["s4"]]["trace"] is None
    # 默认 include_review_chain=true，空链也返回 []
    assert rows[ids["s4"]]["review_chain"] == []

    # include_trace=false（默认）不带 trace 键；include_review_chain=false 不带审核链
    r = client.get(
        BASE,
        params={"format": "jsonl", "status": "approved", "include_review_chain": "false"},
        headers=admin_headers,
    )
    rows2 = [json.loads(line) for line in r.text.strip().splitlines()]
    assert [row["sample_id"] for row in rows2] == [ids["s1"], ids["s2"], ids["s4"]]
    assert all("trace" not in row and "review_chain" not in row for row in rows2)

    # include_expected=false → 隐藏 expected_answer 与 expected_conclusion
    r = client.get(
        BASE,
        params={"format": "jsonl", "status": "approved", "include_expected": "false"},
        headers=admin_headers,
    )
    rows3 = [json.loads(line) for line in r.text.strip().splitlines()]
    assert all(row["expected_answer"] is None and row["expected_conclusion"] is None for row in rows3)


def test_export_json_envelope_and_filters(client, admin_headers):
    ids = _seed(client)
    # 带增强参数的 format=json 返回导出包
    r = client.get(
        BASE,
        params={"format": "json", "status": "approved", "category": "device", "include_trace": "true"},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    assert "attachment" in r.headers["content-disposition"]
    payload = r.json()
    assert set(payload) == {"exported_at", "count", "filters", "samples"}
    assert payload["exported_at"]
    assert payload["count"] == 2
    assert payload["filters"]["status"] == "approved"
    assert payload["filters"]["category"] == "device"
    assert payload["filters"]["include_trace"] is True
    assert payload["filters"]["include_review_chain"] is True
    assert [row["sample_id"] for row in payload["samples"]] == [ids["s1"], ids["s4"]]
    assert payload["samples"][0]["trace"]["id"] == ids["t1"]
    assert payload["samples"][1]["trace"] is None

    # export_format 别名：即使无其它增强参数也返回导出包
    r = client.get(BASE, params={"export_format": "json"}, headers=admin_headers)
    assert r.status_code == 200
    payload = r.json()
    assert isinstance(payload, dict) and payload["count"] == 3
    assert [row["sample_id"] for row in payload["samples"]] == [ids["s1"], ids["s2"], ids["s4"]]
    assert payload["filters"]["status"] == "approved"

    # status=all 不注入默认 approved 过滤
    r = client.get(BASE, params={"format": "json", "status": "all"}, headers=admin_headers)
    payload = r.json()
    assert payload["count"] == 4
    assert [row["sample_id"] for row in payload["samples"]] == [
        ids["s1"], ids["s2"], ids["s3"], ids["s4"],
    ]
    assert payload["filters"]["status"] == "all"

    # 默认 status 仍是 approved：只加 category（新参数）也不会带出 pending
    r = client.get(BASE, params={"format": "json", "category": "device"}, headers=admin_headers)
    payload = r.json()
    assert [row["sample_id"] for row in payload["samples"]] == [ids["s1"], ids["s4"]]
    assert payload["filters"]["status"] == "approved"


def test_export_csv_columns_bom_and_json_cells(client, admin_headers):
    ids = _seed(client)
    r = client.get(
        BASE,
        params={"format": "csv", "status": "approved", "include_trace": "true"},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    assert "text/csv" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")
    reader = csv.DictReader(io.StringIO(r.text.lstrip("\ufeff")))
    expected_columns = [
        "sample_id", "sample_version", "question", "expected_answer", "expected_conclusion",
        "category", "device_model", "status", "source_type", "source_feedback_id",
        "trace_id", "pipeline_version", "kb_version", "prompt_version", "replay_snapshot_ref",
        "review_chain", "trace",
    ]
    assert reader.fieldnames == expected_columns
    rows = list(reader)
    assert [int(row["sample_id"]) for row in rows] == [ids["s1"], ids["s2"], ids["s4"]]
    first = rows[0]
    assert first["question"] == "设备黑屏怎么办"
    assert first["expected_answer"] == "检查电源适配器并重启设备"
    assert first["status"] == "approved"
    assert first["source_type"] == "feedback" and first["source_feedback_id"] == "501"
    assert first["trace_id"] == str(ids["t1"])
    assert first["pipeline_version"] == "pipe-t1"
    assert first["replay_snapshot_ref"] == "snap/1.json"
    assert json.loads(first["review_chain"]) == [{"action": "approve", "actor": "admin"}]
    trace = json.loads(first["trace"])
    assert trace["id"] == ids["t1"]
    assert set(trace) == {
        "id", "conclusion", "kb_candidates", "log_patterns", "timings",
        "pipeline_version", "kb_version", "prompt_version", "created_at",
    }
    # 无 trace 的样本 trace 单元格为空串；review_chain 仍是合法 JSON
    second = rows[1]
    assert second["trace"] == ""
    assert json.loads(second["review_chain"]) == []
    # 含逗号/引号的问题字段走 CSV 转义（写一条带特殊字符的样本再导）
    from app.database import session as session_module
    from app.models import GoldenSample
    db = session_module.create_session()
    db.add(GoldenSample(question='带,逗号和"引号"', expected_answer="a,b", status="approved", category="special"))
    db.commit()
    db.close()
    r = client.get(BASE, params={"format": "csv", "category": "special"}, headers=admin_headers)
    special_rows = list(csv.DictReader(io.StringIO(r.text.lstrip("\ufeff"))))
    assert len(special_rows) == 1
    assert special_rows[0]["question"] == '带,逗号和"引号"'
    assert special_rows[0]["expected_answer"] == "a,b"

    # 关闭可选列：header 只含基础列；include_expected/answer=false 时值为空
    r = client.get(
        BASE,
        params={
            "format": "csv", "status": "approved", "include_trace": "false",
            "include_review_chain": "false", "include_expected": "false", "include_answer": "false",
        },
        headers=admin_headers,
    )
    reader = csv.DictReader(io.StringIO(r.text.lstrip("\ufeff")))
    assert reader.fieldnames == expected_columns[:15]
    rows = list(reader)
    assert all(row["expected_answer"] == "" and row["expected_conclusion"] == "" for row in rows)
    assert "review_chain" not in rows[0] and "trace" not in rows[0]


def test_export_sample_ids_sampling_and_validation(client, admin_headers):
    ids = _seed(client)
    all_ids = [ids["s1"], ids["s2"], ids["s3"], ids["s4"]]

    # sample_ids 过滤：按 id 升序输出，不按传入顺序
    r = client.get(
        BASE,
        params={"format": "json", "status": "all", "sample_ids": f"{ids['s4']},{ids['s1']}"},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    payload = r.json()
    assert [row["sample_id"] for row in payload["samples"]] == [ids["s1"], ids["s4"]]
    assert payload["count"] == 2
    assert payload["filters"]["sample_ids"] == [ids["s4"], ids["s1"]]

    # 多条件组合：category + device_model + source_type
    r = client.get(
        BASE,
        params={
            "format": "json", "status": "all", "category": "device",
            "device_model": "X1", "source_type": "feedback",
        },
        headers=admin_headers,
    )
    payload = r.json()
    assert [row["sample_id"] for row in payload["samples"]] == [ids["s1"], ids["s3"]]
    assert payload["filters"]["source_type"] == "feedback"

    # 稳定抽样：同样筛选 + 同样 seed 结果一致；输出按 id 升序；sample_size > 总数时取全部
    first = client.get(
        BASE, params={"export_format": "json", "status": "all", "sample_size": 2, "seed": 7},
        headers=admin_headers,
    ).json()
    second = client.get(
        BASE, params={"export_format": "json", "status": "all", "sample_size": 2, "seed": 7},
        headers=admin_headers,
    ).json()
    picked = [row["sample_id"] for row in first["samples"]]
    assert len(picked) == 2 and picked == sorted(picked)
    assert picked == [row["sample_id"] for row in second["samples"]]
    assert set(picked).issubset(set(all_ids))
    assert first["filters"]["sample_size"] == 2 and first["filters"]["seed"] == 7
    # 在同样筛选下与另一 seed 对比（4 选 2 不同 seed 大概率不同；固定选 seed 7/8 验证一次）
    other = client.get(
        BASE, params={"export_format": "json", "status": "all", "sample_size": 2, "seed": 8},
        headers=admin_headers,
    ).json()
    assert len(other["samples"]) == 2
    # 不提供 sample_size 时全部返回（approved 3 条）
    full = client.get(BASE, params={"export_format": "json"}, headers=admin_headers).json()
    assert full["count"] == 3 and full["filters"]["sample_size"] is None
    # sample_size 超过可用样本数时返回可用全部
    small = client.get(
        BASE, params={"export_format": "json", "category": "network", "sample_size": 10},
        headers=admin_headers,
    ).json()
    assert [row["sample_id"] for row in small["samples"]] == [ids["s2"]]

    # 非法参数 → 422
    for bad_params in (
        {"sample_ids": "abc"},
        {"sample_ids": f"{ids['s1']},,{ids['s2']}"},
        {"sample_ids": ""},
        {"sample_ids": "0"},
        {"sample_ids": str(ids["s1"]) + ","},
        {"sample_size": 0},
        {"sample_size": 1001},
        {"sample_size": "abc"},
        {"status": "bogus"},
        {"format": "xml"},
        {"export_format": "xml"},
    ):
        r = client.get(BASE, params=bad_params, headers=admin_headers)
        assert r.status_code == 422, f"{bad_params} -> {r.status_code}: {r.text}"
    # 不存在的 id 只是空集，不报错
    r = client.get(BASE, params={"export_format": "json", "sample_ids": "999999"}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["count"] == 0 and r.json()["samples"] == []


def test_export_requires_login(anon_client):
    r = anon_client.get(BASE)
    assert r.status_code == 401


def _seed_bulk_approved(count: int) -> None:
    """批量种入 approved 样本，覆盖单次导出上限 5000 的边界。"""
    from app.database import session as session_module
    from app.models import GoldenSample

    db = session_module.create_session()
    try:
        rows = [
            {
                "question": f"批量问题{i}",
                "expected_answer": f"批量答案{i}",
                "expected_conclusion": "answered",
                "category": "bulk",
                "device_model": "B1",
                "status": "approved",
                "source_type": "manual",
                "sample_version": 1,
            }
            for i in range(count)
        ]
        db.execute(GoldenSample.__table__.insert(), rows)
        db.commit()
    finally:
        db.close()


def test_export_default_formats_allow_more_than_5000_rows(client, admin_headers):
    """仅用旧参数（format / include_answer / include_internal）的默认导出不得被新上限拦成 422。"""
    _seed_bulk_approved(5001)

    # 默认 JSONL：旧入口不传任何参数
    r = client.get(BASE, headers=admin_headers)
    assert r.status_code == 200, r.text
    lines = r.text.strip().splitlines()
    assert len(lines) == 5001
    assert json.loads(lines[0])["sample_id"] == json.loads(lines[-1])["sample_id"] - 5000

    # 旧 CSV 参数：format=csv（含表头共 5002 行）
    r = client.get(BASE, params={"format": "csv"}, headers=admin_headers)
    assert r.status_code == 200, r.text
    reader = csv.DictReader(io.StringIO(r.text.lstrip("\ufeff")))
    rows = list(reader)
    assert len(rows) == 5001
    assert rows[0]["question"] == "批量问题0" and rows[-1]["question"] == "批量问题5000"

    # 旧 Markdown 参数：format=markdown（表头/分隔线两行 + 5001 数据行）
    r = client.get(BASE, params={"format": "markdown"}, headers=admin_headers)
    assert r.status_code == 200, r.text
    assert len(r.text.strip().splitlines()) == 5001 + 2
    assert "批量问题5000" in r.text


def test_export_limit_still_applies_to_enhanced_requests(client, admin_headers):
    _seed_bulk_approved(5001)
    enhanced_params = [
        {"format": "jsonl", "status": "all"},
        {"format": "csv", "category": "bulk"},
        {"format": "markdown", "source_type": "manual"},
        {"export_format": "json"},
        {"format": "json", "include_trace": "true"},
        {"format": "jsonl", "include_review_chain": "false"},
        {"format": "jsonl", "seed": "7"},
    ]
    for params in enhanced_params:
        r = client.get(BASE, params=params, headers=admin_headers)
        assert r.status_code == 422, f"{params} -> {r.status_code}: {r.text}"
        assert "5000" in r.text

    # 增强导出仍可用稳定抽样显式收敛到上限内，而非被一刀切拒绝。
    r = client.get(
        BASE,
        params={"export_format": "json", "status": "all", "sample_size": 1000, "seed": 42},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["count"] == 1000 and len(payload["samples"]) == 1000
    assert payload["filters"]["sample_size"] == 1000 and payload["filters"]["seed"] == 42
