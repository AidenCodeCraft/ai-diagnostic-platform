"""P3 观测指标测试（只读数据库，不连 broker / Milvus）。"""

from datetime import datetime, timedelta, timezone

from app.models import AgentTask, RetrievalTrace
from app.services.diagnostics.pipeline_metrics import PipelineMetrics


def _task(db, task_id, stage, status, error=None, age_seconds=0):
    task = AgentTask(
        task_id=task_id,
        log_id=1,
        status=status,
        state=stage,
        error_message=error,
        updated_at=datetime.now(timezone.utc) - timedelta(seconds=age_seconds),
    )
    db.add(task)
    db.commit()
    return task


def test_ingest_stats_counts_and_failures(db_session):
    _task(db_session, "1:parse:0", "parse", "succeeded")
    _task(db_session, "1:parse:1", "parse", "succeeded")
    _task(db_session, "1:template:0", "template", "failed", error="boom")
    _task(db_session, "1:compress:0", "compress", "running", age_seconds=120)

    stats = PipelineMetrics(db_session).ingest_stats()

    assert stats["total"] == 4
    assert stats["by_status"]["succeeded"] == 2
    assert stats["by_stage"]["parse"]["succeeded"] == 2
    assert stats["healthy"] is False
    assert stats["failed"][0]["error"] == "boom"
    assert stats["running_oldest_seconds"] >= 100


def test_ingest_stats_healthy_when_no_failures(db_session):
    _task(db_session, "1:parse:0", "parse", "succeeded")
    stats = PipelineMetrics(db_session).ingest_stats()
    assert stats["healthy"] is True
    assert stats["failed"] == []


def _trace(db, question, total_ms, candidates, conclusion):
    trace = RetrievalTrace(
        question=question,
        timings={"total_ms": total_ms, "kb_ms": total_ms / 2},
        kb_candidates={"candidates": candidates},
        conclusion=conclusion,
    )
    db.add(trace)
    db.commit()
    return trace


def test_retrieval_stats_zero_hit_and_latency(db_session):
    _trace(db_session, "q1", 100, [{"section": "现象"}], "answered")
    _trace(db_session, "q2", 200, [{"section": "现象"}], "answered")
    _trace(db_session, "q3", 900, [], "no_kb_entry")
    _trace(db_session, "q4", 300, [], "ask_slot")

    stats = PipelineMetrics(db_session).retrieval_stats(window_hours=24)

    assert stats["count"] == 4
    assert stats["zero_hit_rate"] == 0.5
    assert stats["latency_ms"]["p50"] is not None
    assert stats["latency_ms"]["max"] == 900
    assert stats["conclusions"]["answered"] == 2


def test_retrieval_stats_empty_window_is_none_not_zero(db_session):
    stats = PipelineMetrics(db_session).retrieval_stats()
    assert stats["count"] == 0
    assert stats["zero_hit_rate"] is None
    assert stats["latency_ms"]["p50"] is None


def test_retrieval_stats_respects_window(db_session):
    old = RetrievalTrace(
        question="old",
        timings={"total_ms": 50},
        kb_candidates={"candidates": [{"section": "x"}]},
        conclusion="answered",
        created_at=datetime.now(timezone.utc) - timedelta(hours=48),
    )
    db_session.add(old)
    db_session.commit()

    assert PipelineMetrics(db_session).retrieval_stats(window_hours=24)["count"] == 0
    assert PipelineMetrics(db_session).retrieval_stats(window_hours=72)["count"] == 1


def test_day_window_starts_at_local_midnight(db_session):
    """「当天」对齐本地自然日 00:00：昨天下午的记录不能算进今天。

    回归用例：此前用滚动 24 小时，导致当天一条对话都没有时，检索质量仍显示
    「提问数 1 / 已回答 1 / 有效率 100%」。
    """
    from app.services.diagnostics.pipeline_metrics import _window_since

    since = _window_since(24)
    assert since is not None
    # 起点必须落在本地零点（转成 UTC 后时分秒仍为 0 或对应时区偏移后的整点）
    local = since.astimezone()
    assert (local.hour, local.minute, local.second) == (0, 0, 0)
    assert local.date() == datetime.now().astimezone().date()


def test_retrieval_stats_today_ignores_yesterday(db_session):
    """昨天本地下午的记录不计入「当天」窗口。"""
    yesterday_afternoon = (
        datetime.now().astimezone().replace(hour=15, minute=0, second=0, microsecond=0)
        - timedelta(days=1)
    ).astimezone(timezone.utc)
    db_session.add(
        RetrievalTrace(
            question="昨天的提问",
            timings={"total_ms": 80},
            kb_candidates={"candidates": [{"section": "x"}]},
            conclusion="answered",
            created_at=yesterday_afternoon,
        )
    )
    db_session.commit()

    stats = PipelineMetrics(db_session).retrieval_stats(window_hours=24)
    assert stats["count"] == 0
    assert stats["zero_hit_rate"] is None
    assert stats["conclusion_breakdown"] == []


class FakeEmbedder:
    provider_name = "BGEEmbedder"
    dimension = 1024


class FakeService:
    collection_name = "knowledge_chunks_v3"
    available = True
    schema_error = None
    _collection = None


def test_vector_health_reports_semantic_provider(db_session, monkeypatch):
    import app.services.knowledge.embedding as embedding_module

    monkeypatch.setattr(embedding_module, "get_embedder", lambda: FakeEmbedder())

    health = PipelineMetrics(db_session, vector_service=FakeService()).vector_health()

    assert health["embedding_provider"] == "BGEEmbedder"
    assert health["embedding_dimension"] == 1024
    assert health["is_semantic"] is True
    assert health["collection"] == "knowledge_chunks_v3"
    assert health["schema_error"] is None


def test_vector_health_flags_hashing_provider(db_session, monkeypatch):
    import app.services.knowledge.embedding as embedding_module

    class HashEmbedder:
        provider_name = "HashingEmbedder"
        dimension = 512

    monkeypatch.setattr(embedding_module, "get_embedder", lambda: HashEmbedder())

    health = PipelineMetrics(db_session, vector_service=FakeService()).vector_health()
    assert health["is_semantic"] is False


def test_pipeline_health_endpoint(client, admin_headers):
    resp = client.get("/api/v1/logs/pipeline/health", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) >= {"ingest", "retrieval", "vector", "generated_at"}
    assert body["ingest"]["total"] >= 0


def test_image_cost_stats_sums_usage(db_session):
    from app.models import ChatImageUpload

    db_session.add_all([
        ChatImageUpload(
            filename="a.png", status="succeeded", recognize_path="ocr",
            usage={"ocr_pages": 2},
        ),
        ChatImageUpload(
            filename="b.png", status="succeeded", recognize_path="ocr+vision",
            usage={"ocr_pages": 1, "vision_usage": {"prompt_tokens": 1300, "completion_tokens": 300}},
        ),
        ChatImageUpload(filename="c.png", status="failed"),
    ])
    db_session.commit()

    stats = PipelineMetrics(db_session).image_cost_stats(window_hours=24)

    assert stats["images"] == 3
    assert stats["by_status"]["succeeded"] == 2
    assert stats["ocr_pages"] == 3
    assert stats["vision_input_tokens"] == 1300
    assert stats["vision_output_tokens"] == 300
    # 3 页 OCR + 1300 输入 + 300 输出
    expected = 3 * 0.0015 + 1300 * 2 / 1e6 + 300 * 8 / 1e6
    assert abs(stats["estimated_cost_yuan"] - round(expected, 4)) < 1e-6


def test_image_cost_stats_handles_empty_usage(db_session):
    from app.models import ChatImageUpload

    db_session.add(ChatImageUpload(filename="x.png", status="pending", usage=None))
    db_session.commit()

    stats = PipelineMetrics(db_session).image_cost_stats()
    assert stats["images"] == 1
    assert stats["estimated_cost_yuan"] == 0


def test_snapshot_includes_image_cost(client, admin_headers):
    body = client.get("/api/v1/logs/pipeline/health", headers=admin_headers).json()
    assert "image_cost" in body
    assert "estimated_cost_yuan" in body["image_cost"]


# ----------------------------------------------------------------------
# 运行监控补全的显示点位（m02470）
# ----------------------------------------------------------------------


def test_ingest_stats_status_breakdown_is_ordered(db_session):
    _task(db_session, "1:parse:0", "parse", "succeeded")
    _task(db_session, "1:parse:1", "parse", "failed", error="boom")
    _task(db_session, "1:template:0", "template", "running")

    stats = PipelineMetrics(db_session).ingest_stats()

    breakdown = {item["status"]: item for item in stats["status_breakdown"]}
    assert set(breakdown) == {"succeeded", "failed", "running"}
    assert breakdown["failed"]["label"] == "失败"
    assert breakdown["running"]["label"] == "运行中"
    assert breakdown["succeeded"]["count"] == 1
    # 占比之和约等于 1（share 保留 4 位小数，允许舍入误差）
    assert abs(sum(item["share"] for item in stats["status_breakdown"]) - 1.0) < 1e-3


def test_ingest_stats_stage_details_have_labels_and_failure_rate(db_session):
    _task(db_session, "1:parse:0", "parse", "succeeded")
    _task(db_session, "1:parse:1", "parse", "failed", error="boom")

    stats = PipelineMetrics(db_session).ingest_stats()

    parse_row = next(item for item in stats["stage_details"] if item["stage"] == "parse")
    assert parse_row["label"] == "解析"          # 阶段中文名，不再是生英文
    assert parse_row["total"] == 2
    assert parse_row["failed"] == 1
    assert parse_row["failure_rate"] == 0.5
    # 耗时字段必须存在（前端要显示平均/P95）
    assert "avg_duration_seconds" in parse_row
    assert "p95_duration_seconds" in parse_row


def test_ingest_stats_failed_task_carries_attempts_and_filename(db_session):
    from app.models import Log

    db_session.add(Log(filename="device.log", file_path="/tmp/device.log", status="uploaded"))
    db_session.commit()

    failed = _task(db_session, "1:template:0", "template", "failed", error="boom")
    failed.steps = '{"attempts": 2}'
    db_session.commit()

    stats = PipelineMetrics(db_session).ingest_stats()

    row = stats["failed"][0]
    assert row["task_id"] == "1:template:0"
    assert row["log_filename"] == "device.log"   # 联查 logs.filename
    assert row["stage_label"] == "模板匹配"
    assert row["attempts"] == 2
    assert row["max_attempts"] == 3
    assert stats["failed_total"] == 1
    assert stats["failed_truncated"] is False


def test_ingest_stats_marks_failed_list_truncated(db_session):
    from app.services.diagnostics.pipeline_metrics import FAILED_LIST_LIMIT

    for index in range(FAILED_LIST_LIMIT + 3):
        _task(db_session, f"1:parse:{index}", "parse", "failed", error="boom")

    stats = PipelineMetrics(db_session).ingest_stats()

    assert stats["failed_total"] == FAILED_LIST_LIMIT + 3
    assert len(stats["failed"]) == FAILED_LIST_LIMIT
    assert stats["failed_truncated"] is True     # 必须显式告诉前端被截断了


def test_failed_tasks_pagination(db_session):
    for index in range(5):
        _task(db_session, f"1:parse:{index}", "parse", "failed", error="boom")

    metrics = PipelineMetrics(db_session)
    first = metrics.failed_tasks(window_hours=24, page=1, page_size=2)
    second = metrics.failed_tasks(window_hours=24, page=3, page_size=2)

    assert first["total"] == 5
    assert len(first["items"]) == 2
    assert first["page"] == 1
    assert len(second["items"]) == 1


def test_retrieval_stats_p99_trend_and_ineffective_rate(db_session):
    _trace(db_session, "q1", 100, [{"section": "现象"}], "answered")
    _trace(db_session, "q2", 900, [], "no_kb_entry")
    _trace(db_session, "q3", 400, [], "ask_slot")

    stats = PipelineMetrics(db_session).retrieval_stats(window_hours=24)

    assert stats["latency_ms"]["p99"] is not None
    assert stats["latency_ms"]["max"] == 900
    # refused/ask_slot/no_kb_entry/time_mismatch 都算「没真正回答」
    assert stats["ineffective_rate"] == round(2 / 3, 4)
    assert stats["zero_hit_count"] == 2
    assert stats["sampled"] is False             # 未达采样上限
    assert stats["sample_limit"] == 2000

    labels = {item["conclusion"]: item for item in stats["conclusion_breakdown"]}
    assert labels["no_kb_entry"]["label"] == "知识库无条目"
    assert labels["no_kb_entry"]["ineffective"] is True
    assert labels["answered"]["ineffective"] is False

    assert stats["trend"], "趋势序列不能为空"
    assert stats["trend_granularity"] == "hour"


def test_question_samples_filters_zero_hit(db_session):
    _trace(db_session, "命中的问题", 100, [{"section": "现象"}], "answered")
    _trace(db_session, "没命中的问题", 200, [], "no_kb_entry")

    metrics = PipelineMetrics(db_session)
    zero = metrics.question_samples(window_hours=24, filter_kind="zero_hit")
    answered = metrics.question_samples(window_hours=24, filter_kind="answered")

    assert zero["total"] == 1
    assert zero["items"][0]["question"] == "没命中的问题"
    assert zero["items"][0]["zero_hit"] is True
    assert zero["items"][0]["conclusion_label"] == "知识库无条目"
    assert answered["total"] == 1
    assert answered["items"][0]["zero_hit"] is False


def test_image_cost_stats_path_details_cache_and_success_rate(db_session):
    from app.models import ChatImageUpload

    db_session.add_all([
        ChatImageUpload(
            filename="a.png", status="succeeded", recognize_path="ocr",
            usage={"ocr_pages": 2},
        ),
        ChatImageUpload(
            filename="b.png", status="succeeded", recognize_path="ocr+vision",
            usage={"ocr_pages": 1, "vision_usage": {"prompt_tokens": 1300, "completion_tokens": 300}},
        ),
        ChatImageUpload(
            filename="c.png", status="succeeded", recognize_path="ocr",
            usage={"reused_from": 1},           # 命中缓存的复用
        ),
        ChatImageUpload(filename="d.png", status="failed", recognize_path="ocr"),
    ])
    db_session.commit()

    stats = PipelineMetrics(db_session).image_cost_stats(window_hours=24)

    assert stats["success_rate"] == 0.75
    assert stats["failed_images"] == 1
    assert stats["cached_reuses"] == 1
    assert stats["cache_reuse_rate"] == 0.25
    assert stats["avg_tokens_per_image"] == round(1600 / 4, 1)

    paths = {item["path"]: item for item in stats["path_details"]}
    assert paths["ocr"]["label"] == "OCR 文本提取"
    assert paths["ocr+vision"]["label"] == "OCR + 图像理解"
    assert paths["ocr+vision"]["tokens"] == 1600
    assert paths["ocr+vision"]["avg_tokens"] == 1600.0
    assert paths["ocr"]["cost_share"] is not None
    # 费用占比之和为 1
    assert abs(sum(item["cost_share"] for item in stats["path_details"]) - 1.0) < 1e-6

    assert stats["daily_trend"], "每日费用趋势不能为空"
    assert stats["unit_prices"]["ocr_per_page"] == 0.0015


def test_pipeline_failed_tasks_endpoint(client, admin_headers):
    resp = client.get(
        "/api/v1/logs/pipeline/failed-tasks",
        params={"window_hours": 24, "page": 1, "page_size": 10},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) >= {"items", "total", "page", "page_size"}


def test_pipeline_questions_endpoint(client, admin_headers):
    resp = client.get(
        "/api/v1/logs/pipeline/questions",
        params={"window_hours": 24, "filter_kind": "zero_hit"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["filter"] == "zero_hit"
    assert "items" in body


def test_pipeline_endpoints_reject_anonymous(anon_client):
    for path in ("/api/v1/logs/pipeline/failed-tasks", "/api/v1/logs/pipeline/questions"):
        assert anon_client.get(path).status_code == 401
