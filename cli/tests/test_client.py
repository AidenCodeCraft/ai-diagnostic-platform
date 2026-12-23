import json
from pathlib import Path

import httpx
import pytest
from click.testing import CliRunner

from ai_diagnostic import AnalysisResult, ChatReply, DiagnosticClient
from ai_diagnostic import cli as cli_module


def make_client(handler):
    client = DiagnosticClient("http://test/api/v1")
    client._client.close()
    client._client = httpx.Client(transport=httpx.MockTransport(handler))
    return client


def test_login_installs_token_and_rejects_empty_token():
    def handler(request):
        return httpx.Response(200, json={"access_token": "tok"})

    client = make_client(handler)
    try:
        assert client.login("alice", "secret") == "tok"
        assert client._token == "tok"
        assert client._client.headers["Authorization"] == "Bearer tok"
    finally:
        client.close()

    bad = make_client(lambda request: httpx.Response(200, json={}))
    try:
        with pytest.raises(RuntimeError, match="access_token"):
            bad.login("alice", "secret")
    finally:
        bad.close()


def test_analysis_requests_match_backend_query_contract():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"id": 3, "status": "pending"})

    client = make_client(handler)
    try:
        client.run_analysis(7, model="m1", query="定位根因")
        client.run_analysis_async(
            7, model="m1", query="定位根因", request_id="r1", session_id=4
        )
    finally:
        client.close()

    assert seen[0] == (
        "POST",
        "/api/v1/analyses/run",
        {"log_id": "7", "model": "m1", "user_query": "定位根因"},
    )
    assert seen[1] == (
        "POST",
        "/api/v1/analyses/async",
        {
            "log_id": "7",
            "model": "m1",
            "user_query": "定位根因",
            "request_id": "r1",
            "session_id": "4",
        },
    )


def test_analyze_log_uploads_submits_and_polls(tmp_path):
    log = tmp_path / "device.log"
    log.write_text("boot error", encoding="utf-8")
    calls = []
    poll_count = {"n": 0}

    def handler(request):
        calls.append((request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/logs/upload"):
            return httpx.Response(200, json={"id": 9})
        if request.url.path.endswith("/analyses/async"):
            return httpx.Response(200, json={"id": 12, "status": "pending"})
        if request.url.path.endswith("/analyses/12"):
            poll_count["n"] += 1
            if poll_count["n"] == 1:
                return httpx.Response(200, json={"id": 12, "status": "running"})
            return httpx.Response(
                200,
                json={
                    "id": 12,
                    "log_id": 9,
                    "status": "completed",
                    "summary": "启动失败",
                    "root_cause": "镜像损坏",
                    "confidence": 0.8,
                    "next_steps": ["重新烧录"],
                },
            )
        return httpx.Response(404)

    client = make_client(handler)
    try:
        result = client.analyze_log(log, model="m1", query="查启动", poll_interval=0)
    finally:
        client.close()

    assert isinstance(result, AnalysisResult)
    assert result.status == "completed"
    assert result.summary == "启动失败"
    assert result.next_steps == ["重新烧录"]
    assert result.diagnosis_markdown == "启动失败"
    assert poll_count["n"] == 2
    assert calls[1][1]["log_id"] == "9"
    assert calls[1][1]["user_query"] == "查启动"
    assert calls[2][0].endswith("/analyses/12")


def test_analyze_log_times_out_without_polling_forever(tmp_path):
    log = tmp_path / "device.log"
    log.write_text("x", encoding="utf-8")
    polls = []

    def handler(request):
        if request.url.path.endswith("/logs/upload"):
            return httpx.Response(200, json={"id": 9})
        if request.url.path.endswith("/analyses/async"):
            return httpx.Response(200, json={"id": 12})
        polls.append(request.url.path)
        return httpx.Response(200, json={"id": 12, "status": "pending"})

    client = make_client(handler)
    try:
        with pytest.raises(TimeoutError):
            client.analyze_log(log, poll_interval=0, max_wait=0)
    finally:
        client.close()
    assert len(polls) == 1


def test_chat_sends_content_and_reads_reply():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"reply": "检查供电", "model": "m1"})

    client = make_client(handler)
    try:
        reply = client.chat(5, "为什么重启？", "m1")
    finally:
        client.close()

    assert captured["body"] == {"content": "为什么重启？", "model": "m1"}
    assert isinstance(reply, ChatReply)
    assert reply.content == "检查供电"
    assert reply.model == "m1"


def test_search_knowledge_uses_real_pagination_params_and_shape():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json={"items": [{"id": 1}], "total": 1})

    client = make_client(handler)
    try:
        result = client.search_knowledge("串口乱码", limit=5)
    finally:
        client.close()

    assert seen == {
        "path": "/api/v1/knowledge/search",
        "params": {"q": "串口乱码", "page": "1", "page_size": "5"},
    }
    assert result["items"][0]["id"] == 1


def test_cli_no_wait_submits_async_analysis(tmp_path, monkeypatch):
    log = tmp_path / "device.log"
    log.write_text("x", encoding="utf-8")
    calls = {}

    class FakeClient:
        _token = "tok"

        def upload_log(self, path):
            return {"id": 7}

        def run_analysis_async(self, log_id, model=None, query=""):
            calls.update(log_id=log_id, model=model, query=query)
            return {"id": 8, "status": "pending"}

        def close(self):
            calls["closed"] = True

    monkeypatch.setattr(cli_module, "get_client", lambda: FakeClient())
    result = CliRunner().invoke(cli_module.main, ["analyze", str(log), "--no-wait"])
    assert result.exit_code == 0, result.output
    assert calls == {"log_id": 7, "model": "deepseek-v4-flash", "query": "请分析此日志中的错误", "closed": True}
    assert "分析 ID: 8" in result.output
