import tempfile
from pathlib import Path

from app.services.diagnostics.keyword_context_locator import KeywordContextLocator


def _write(lines):
    handle = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8")
    handle.write("\n".join(lines))
    handle.close()
    return handle.name


def test_locator_returns_context_around_keyword():
    path = _write([
        "boot start",
        "noise 1",
        "noise 2",
        "[MASTER_Start 0259] pri: 2.6.11.2_L3C_10",
        "noise 3",
        "noise 4",
        "noise 5",
    ])
    try:
        result = KeywordContextLocator(context_lines=2).locate(path, ["master_start"])
        assert result.hit_count == 1
        text = result.text
        assert "[行4] [MASTER_Start 0259] pri: 2.6.11.2_L3C_10" in text
        assert "[行2] noise 1" in text
        assert "[行6] noise 4" in text
        assert "noise 5" not in text
    finally:
        Path(path).unlink(missing_ok=True)


def test_locator_handles_multiple_hits_and_skips_gap():
    path = _write([
        "a",
        "hit-one master_start",
        "b",
        "c",
        "d",
        "e",
        "hit-two master_start",
        "f",
    ])
    try:
        result = KeywordContextLocator(context_lines=1).locate(path, ["master_start"])
        assert result.hit_count == 2
        assert "跳过" in result.text
    finally:
        Path(path).unlink(missing_ok=True)


def test_locator_caps_hits_and_reports_truncation():
    lines = [f"line {i} master_start" for i in range(50)]
    path = _write(lines)
    try:
        result = KeywordContextLocator(context_lines=0, max_hits=5).locate(path, ["master_start"])
        assert result.hit_count == 5
        assert result.truncated is True
    finally:
        Path(path).unlink(missing_ok=True)


def test_locator_returns_empty_for_unknown_keyword():
    path = _write(["hello", "world"])
    try:
        result = KeywordContextLocator().locate(path, ["not_present_anywhere"])
        assert result.hit_count == 0
        assert result.text == ""
    finally:
        Path(path).unlink(missing_ok=True)


def test_locator_before_limit_only_scans_prefix():
    path = _write([
        "master_start in prefix",
        *[f"noise {i} " + "x" * 80 for i in range(200)],
        "master_start in tail",
    ])
    try:
        result = KeywordContextLocator().locate(
            path, ["master_start"], before=True, limit_bytes=512,
        )
        assert result.before is True
        assert result.hit_count == 1
        assert result.scanned_bytes <= 512
        assert "prefix" in result.text
    finally:
        Path(path).unlink(missing_ok=True)
