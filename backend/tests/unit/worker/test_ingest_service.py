"""日志处理纯逻辑测试（P2 步骤 1）。"""

from app.worker.ingest_service import (
    MAX_CHUNKS,
    ChunkPlan,
    mask_variables,
    normalize_line,
    plan_chunks,
    plan_chunks_for_file,
    stage_progress,
    template_id,
    template_source,
)


def test_plan_chunks_covers_whole_file():
    plans = plan_chunks(120, chunk_bytes=50)
    assert [plan.index for plan in plans] == [0, 1, 2]
    assert [plan.length for plan in plans] == [50, 50, 20]
    assert plans[-1].end == 120


def test_plan_chunks_single_small_file():
    plans = plan_chunks(10, chunk_bytes=1024)
    assert plans == [ChunkPlan(index=0, start=0, length=10)]


def test_plan_chunks_empty_file():
    assert plan_chunks(0) == [ChunkPlan(index=0, start=0, length=0)]


def test_plan_chunks_caps_chunk_count():
    plans = plan_chunks(10 * 1024 * 1024, chunk_bytes=1)
    assert len(plans) == MAX_CHUNKS


def test_plan_chunks_for_file_aligns_to_complete_utf8_lines(tmp_path):
    path = tmp_path / "lines.log"
    path.write_bytes("第一行\n第二行内容\nthird\n".encode("utf-8"))
    plans = plan_chunks_for_file(path, chunk_bytes=5)
    assert plans[0].start == 0
    assert plans[-1].end == path.stat().st_size
    for previous, current in zip(plans, plans[1:]):
        assert current.start == previous.end
    pieces = []
    with path.open("rb") as handle:
        for plan in plans:
            handle.seek(plan.start)
            piece = handle.read(plan.length)
            piece.decode("utf-8")  # 边界处不能切开多字节字符
            pieces.append(piece)
    assert b"".join(pieces) == path.read_bytes()
    assert all(piece.endswith(b"\n") for piece in pieces[:-1])


def test_plan_chunks_for_file_empty_and_single_line(tmp_path):
    empty = tmp_path / "empty.log"
    empty.write_bytes(b"")
    assert plan_chunks_for_file(empty) == [ChunkPlan(index=0, start=0, length=0)]
    single = tmp_path / "single.log"
    single.write_bytes("无换行的一行".encode("utf-8"))
    plans = plan_chunks_for_file(single, chunk_bytes=2)
    assert len(plans) == 1 and plans[0].length == single.stat().st_size


def test_mask_variables_replaces_unstable_tokens():
    line = "2026-08-02 14:20:00 client 192.168.1.7 hex 0x9f3a guid 123e4567-e89b-12d3-a456-426614174000 seq 123456"
    masked = mask_variables(line)

    assert "<TS>" in masked
    assert "<IP>" in masked
    assert "<HEX>" in masked
    assert "<GUID>" in masked
    assert "<NUM>" in masked
    assert "192.168.1.7" not in masked


def test_mask_keeps_enums_and_commands():
    line = "[NL668_4G] pri:  AT+CGDCONT? CHINA MOBILE"
    masked = mask_variables(line)
    assert "AT+CGDCONT" in masked
    assert "CHINA MOBILE" in masked


def test_normalize_line_parses_timestamp_and_module():
    record = normalize_line("[2026-08-02 14:20:00]  [NL668_4G_GetRegSta.. 0719] pri:  AT+CGDCONT? empty")

    assert record is not None
    assert record["ts"] == "2026-08-02 14:20:00"
    assert record["module"].startswith("NL668_4G_GetRegSta..")
    assert "AT+CGDCONT" in record["text"]


def test_normalize_line_skips_stack_traces():
    assert normalize_line("    at com.example.Task.run(Task.java:42)") is None


def test_template_id_is_stable_for_same_shape():
    first = template_id("[APP] Volume:27, 20, 20")
    second = template_id("[APP] Volume:11, 5, 5")

    assert first == second, "数值不同但结构相同的行应归为同一模板"


def test_template_id_differs_for_different_shape():
    assert template_id("[APP] Volume:27") != template_id("[APP] Network registered")


def test_template_source_is_reported():
    source = template_source()
    assert source in ("drain3", "fallback-hash")
    if source == "fallback-hash":
        assert template_id("[APP] x").startswith("h:")


def test_stage_progress_percentages():
    assert stage_progress("parse", 3, 4)["percent"] == 75
    assert stage_progress("parse", 0, 0)["percent"] == 0
    assert stage_progress("parse", 10, 4)["percent"] == 100


def test_drain3_assigns_cluster_ids(tmp_path, monkeypatch):
    from app.worker import ingest_service as svc

    monkeypatch.setattr(svc.settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(svc, "_DRAIN_MINER", None)

    assert svc.template_source() == "drain3"
    first = svc.template_id("[APP] Volume:27, 20, 20")
    second = svc.template_id("[APP] Volume:11, 5, 5")
    other = svc.template_id("[NET] register failed 1078")

    assert first.startswith("d"), "Drain3 生效时不应退化为哈希模板"
    assert first == second
    assert first != other
    assert (tmp_path / "_ingest" / "drain3_state.bin").exists(), "模板库必须落盘"


def test_drain3_state_survives_restart(tmp_path, monkeypatch):
    from app.worker import ingest_service as svc

    monkeypatch.setattr(svc.settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(svc, "_DRAIN_MINER", None)

    before = svc.template_id("[APP] Volume:1, 2, 3")
    svc.reset_drain_miner()          # 模拟 worker 进程重启
    after = svc.template_id("[APP] Volume:7, 8, 9")

    assert before == after, "重启后模板 id 必须保持不变，否则跨文件聚合失效"


def test_fallback_when_drain3_missing(tmp_path, monkeypatch):
    import builtins

    from app.worker import ingest_service as svc

    monkeypatch.setattr(svc.settings, "UPLOAD_DIR", str(tmp_path))
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("drain3"):
            raise ImportError("no drain3")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(svc, "_DRAIN_MINER", None)

    assert svc.template_id("[APP] Volume:1").startswith("h:")
    assert svc.template_source() == "fallback-hash"


# ------------------------------------------------------------------
# 批量模板 id（100MB 性能修复的回归保护）
# ------------------------------------------------------------------


def test_template_ids_batch_falls_back_to_hash_without_drain(monkeypatch):
    import app.worker.ingest_service as svc

    monkeypatch.setattr(svc, "template_source", lambda: "fallback-hash")
    ids = svc.template_ids_batch(["connect failed errno=-110", "connect failed errno=-110", "gps ok"])

    assert len(ids) == 3
    assert all(i.startswith("h:") for i in ids)
    assert ids[0] == ids[1] != ids[2]


def test_template_ids_batch_empty():
    import app.worker.ingest_service as svc

    assert svc.template_ids_batch([]) == []


def test_template_ids_batch_matches_per_line_semantics(monkeypatch):
    """批量与逐行语义一致：同样的输入得到同样的 id 序列。"""
    import app.worker.ingest_service as svc

    monkeypatch.setattr(svc, "template_source", lambda: "fallback-hash")
    lines = ["E/Network connect failed host=10.0.0.1", "I/GPS lat=39.9"]
    batch = svc.template_ids_batch(lines)
    single = [svc.template_id(line) for line in lines]

    assert batch == single


def test_template_mine_limit_is_bounded():
    """挖矿上限必须存在且有限，否则超大日志会把模板阶段拖成瓶颈。"""
    import app.worker.ingest_service as svc

    assert 0 < svc.TEMPLATE_MINE_LIMIT <= 500_000
    assert 0 < svc.TEMPLATE_BATCH_SIZE <= 20_000
