from typing import Any, Dict, List

from fastapi import APIRouter, Form, Query, UploadFile, File

from app.core.upload_staging import staged_upload
from app.services import LogParserService
from app.services.system.system_config import get_upload_policy

router = APIRouter(prefix="/parser", tags=["parser"])

# Keep upload suffixes aligned with LogReader's supported text/archive formats.
PARSER_UPLOAD_SUFFIXES = (
    ".log", ".txt", ".out", ".trace", ".dmesg", ".json", ".csv", ".zip", ".gz",
)


@router.post("/parse")
def parse_log_text(text: str = Form(...)) -> List[Dict[str, object]]:
    """Parse a log text payload into structured events."""
    return LogParserService().parse_text(text)


@router.post("/parse-file")
def parse_log_file(file: UploadFile = File(...)) -> List[Dict[str, object]]:
    """Parse an uploaded log file into structured events."""
    policy = get_upload_policy()
    max_mb = policy["max_upload_mb"]
    max_bytes = policy["max_upload_bytes"]
    with staged_upload(
        file,
        allowed_suffixes=PARSER_UPLOAD_SUFFIXES,
        max_bytes=max_bytes,
        too_large_detail=f"文件超过上传大小限制（{max_mb}MB，{max_bytes} bytes）",
    ) as (_, temp_path):
        return LogParserService().parse_file(temp_path)


@router.post("/parse-structured")
def parse_structured(
    text: str = Form(...),
    force_source: str = Query(default=""),
) -> Dict[str, Any]:
    """Parse text and return a structured ParseResult with statistics."""
    source = force_source.strip() or None
    service = LogParserService()
    events = service.registry.parse_text(text, force_source=source)
    from app.schemas import ParseResult
    return ParseResult.from_events(events, status="completed").model_dump()
