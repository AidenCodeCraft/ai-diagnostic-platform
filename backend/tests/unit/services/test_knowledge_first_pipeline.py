from types import SimpleNamespace

from app.services.diagnostics.diagnosis_pipeline import DiagnosisPipeline


class _Located:
    def __init__(self, snippets):
        self.snippets = snippets
        self.hit_lines = list(range(1, len(snippets) + 1))
        self.matched_keywords = ["master_start"]
        self.scanned_lines = 100
        self.hit_count = len(snippets)

    @property
    def text(self):
        return "\n".join(self.snippets)


def _pipeline():
    pipeline = object.__new__(DiagnosisPipeline)
    pipeline.model = "mock"
    return pipeline


def test_collect_keywords_from_snippet_backticks():
    pipeline = _pipeline()
    items = [{
        "id": 17,
        "title": "设备端",
        "section": "1. 日志搜索版本号",
        "snippet": "检索 `master_start`，命中 [MASTER_Start 0259] pri: 2.6.7.1G_L3C_10",
    }]
    keywords = pipeline._collect_keywords([(items[0], None)])
    assert "master_start" in keywords
    assert "版本" not in keywords


def test_version_answer_prefers_actual_log_value():
    pipeline = _pipeline()
    located = _Located([
        "[行2218] [2026-11-26 11:05:08] [MASTER_Start 0259] pri: 2.6.11.2_L3C_10",
        "[行2219] next line",
    ])
    detections = [{"doc_id": 17, "title": "设备端", "verdict": "hit"}]
    result = pipeline._answer_version_directly(
        [{"title": "设备端", "section": "1. 日志搜索版本号"}], located, detections,
    )
    assert result is not None
    assert "2.6.11.2" in result["summary"]
    assert "2.6.7.1G" in result["root_cause"]
    assert result["pipeline_stages"]["mode"] == "knowledge_first"
    assert result["confidence"] > 0.9
    assert result["trimmed_log"] == located.text


def test_version_answer_returns_none_without_version_line():
    pipeline = _pipeline()
    located = _Located(["## 示例行 只是一段说明，没有版本行"])
    result = pipeline._answer_version_directly([], located, [])
    assert result is None


def test_version_answer_ignores_pri_lines_without_master_start():
    pipeline = _pipeline()
    located = _Located([
        "[行3] 2026-11-26 10:46:14] [Atcmd_Decode_Cmd_C.. 1213] pri: CGPADDR cid[1] addr[100.69.82.107]",
        "[行1998] [MASTER_Start 0259] pri: 2.6.11.2_L3C_10",
    ])
    result = pipeline._answer_version_directly(
        [{"id": 17, "title": "设备端", "section": "1. 日志搜索版本号 > 关键字解释"}], located, [],
    )
    assert result is not None
    assert "2.6.11.2" in result["summary"]
    assert "100.69.82.107" not in result["summary"]
    markdown = result["answer_markdown"]
    assert markdown.startswith("## 问题解答")
    assert "## 关键要点" in markdown
    assert "**当前日志中的程序版本号为：2.6.11.2**" in markdown
    assert "参考来源：" in markdown
    assert result["sources"] and result["sources"][0]["id"] == 17



def test_large_log_without_keywords_skips_full_parse(tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "LARGE_LOG_MB", 1, raising=False)
    log = tmp_path / "large.log"
    log.write_bytes(b"x" * (2 * 1024 * 1024))

    pipeline = object.__new__(DiagnosisPipeline)
    pipeline.model = "mock"
    pipeline.knowledge = SimpleNamespace(search=lambda query, page_size=5: {"items": []})

    result = pipeline.run(str(log), user_query="设备为什么离线？", on_stage=None)
    assert result["support_missing"] is True
    assert result["pipeline_stages"]["mode"] == "large_log_skipped"
    assert "全量解析" in result["summary"]


def test_knowledge_first_reads_version_from_file_head(tmp_path):
    log = tmp_path / "big.log"
    body = "\n".join(
        ["[MASTER_Start 0259] pri: 2.6.11.2_L3C_10"]
        + [f"noise line {i} " + "y" * 60 for i in range(5000)]
    )
    log.write_text(body, encoding="utf-8")

    pipeline = object.__new__(DiagnosisPipeline)
    pipeline.model = "mock"
    pipeline.knowledge = SimpleNamespace(
        search=lambda query, page_size=5: {
            "items": [{
                "id": 17,
                "title": "设备端",
                "section": "1. 日志搜索版本号",
                "snippet": "检索 `master_start` 命中 [MASTER_Start] pri: 版本号",
            }]
        }
    )
    pipeline.profile_service = SimpleNamespace(get=lambda _doc_id: None)

    result = pipeline._knowledge_first(str(log), "这个日志中的程序版本号是多少？", lambda _s: None)
    assert result is not None
    assert "2.6.11.2" in result["summary"]
    assert result["pipeline_stages"]["mode"] == "knowledge_first"

