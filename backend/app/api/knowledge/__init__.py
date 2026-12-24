"""Knowledge Base API — CRUD and search for knowledge documents."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_admin, require_auth
from app.database import session as session_module
from app.schemas import (
    KnowledgeCreate,
    KnowledgeResponse,
    KnowledgeUpdate,
    KnowledgeListResponse,
    KnowledgeSearchResult,
    KnowledgeTreeResponse,
    KnowledgeImageResponse,
)
from app.services import (
    KnowledgeService,
    KnowledgeImageService,
    KnowledgeProfileService,
    KnowledgeFormatService,
    KnowledgeSectionService,
    KnowledgeDocumentMetaService,
    SectionParser,
)
from app.services.knowledge.polish_service import KnowledgePolishService
from app.services.knowledge.templates import list_templates
from app.services.system.system_config import get_upload_policy


class PolishRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=50000)
    doc_type: Optional[str] = None
    title: Optional[str] = None
    selection: bool = False  # true = 仅润色选中片段（不套用模板分节）
    section: Optional[str] = None  # 选中文本所属章节（selection 时用于对齐格式说明）


def get_db_session():
    db = session_module.create_session()
    try:
        yield db
    finally:
        db.close()


def _ingest_images(db: Session, doc_id: int, content: str, base_dir=None) -> None:
    """抽取内容中的图片并入库，若 src 被重写则回写 content。"""
    new_content = KnowledgeImageService(db).process_document_images(
        doc_id, content, base_dir=base_dir,
    )
    if new_content != content:
        KnowledgeService(db).update(doc_id, {"content": new_content}, auto_index=False)


def _standardize(db: Session, doc_id: int) -> Dict[str, Any]:
    """入库强制规范化：内容规范化、分节/元信息落库、诊断剧本生成。"""
    doc = KnowledgeService(db).get(doc_id)
    fmt = KnowledgeFormatService().preview(doc.content or "", doc.doc_type, doc.title)

    doc.content = fmt["normalized_content"]
    doc.status = fmt["status_hint"]
    db.commit()
    db.refresh(doc)

    parsed = SectionParser.parse(doc.content or "", doc.doc_type)
    KnowledgeSectionService(db).replace(doc_id, parsed)
    KnowledgeDocumentMetaService(db).upsert(doc_id, {
        "template_key": doc.doc_type,
        "quality_score": fmt["quality_score"],
        "content_hash": KnowledgeDocumentMetaService.compute_hash(doc.content or ""),
        "features": fmt["features"],
    })

    merged = dict(fmt["profile_draft"])
    meaningful = any(
        merged.get(k) for k in ("symptom", "log_keywords", "log_patterns", "root_cause", "solution")
    )
    if meaningful:
        merged["status"] = "draft" if doc.status == "draft" else "active"
        merged["source"] = "template"
        KnowledgeProfileService(db).upsert(doc_id, merged)

    # 规范化后内容已变化：经统一索引路径重建索引，并把结果持久化为索引状态
    # （失败记 failed + 脱敏错误摘要，可经重试接口恢复；不再静默吞掉）
    from app.services.knowledge.index_state_service import KnowledgeIndexStateService

    KnowledgeIndexStateService(db).index_document(doc_id)
    return fmt


def _doc_payload(db: Session, doc_id: int, fmt=None) -> Dict[str, Any]:
    """返回文档 + 校验结果（issues / quality_score / suggested_keywords）。"""
    doc = KnowledgeService(db).get(doc_id)
    payload = KnowledgeResponse.model_validate(doc).model_dump()
    if fmt is not None:
        payload["issues"] = fmt.get("issues", [])
        payload["quality_score"] = fmt.get("quality_score", 0.0)
        payload["suggested_keywords"] = fmt.get("suggested_keywords", [])
    return payload


router = APIRouter(prefix="/knowledge", tags=["knowledge"])


# ------------------------------------------------------------------
# Create
# ------------------------------------------------------------------


@router.post("", status_code=201, dependencies=[Depends(require_admin)])
def create_document(
    body: KnowledgeCreate,
    db: Session = Depends(get_db_session),
) -> Any:
    """创建知识条目：入库前强制规范化 + 校验（图片、分节、质量分、诊断剧本）。"""
    data = body.model_dump()
    content = data.get("content") or ""
    doc = KnowledgeService(db).create(data, auto_index=False)
    if content:
        _ingest_images(db, doc.id, content)
    if content and (doc.doc_type or "") != "folder":
        fmt = _standardize(db, doc.id)
        return _doc_payload(db, doc.id, fmt)
    return _doc_payload(db, doc.id)


@router.post("/upload", response_model=KnowledgeResponse, status_code=201, dependencies=[Depends(require_admin)])
def upload_document(
    file: UploadFile = File(...),
    category: Optional[str] = Form(default=None),
    doc_type: str = Form(default="manual"),
    parent_id: Optional[int] = Form(default=None),
    db: Session = Depends(get_db_session),
) -> Any:
    """Upload a document file (.md, .txt) and import into knowledge base."""
    from app.core.upload_staging import (
        safe_original_filename,
        safe_original_stem,
        staged_upload,
    )
    from app.services import DocumentImporter

    source_name = safe_original_filename(file.filename)
    policy = get_upload_policy()
    max_mb = policy["max_upload_mb"]
    max_bytes = policy["max_upload_bytes"]
    with staged_upload(
        file,
        allowed_suffixes=(".md", ".txt", ".log", ".text"),
        max_bytes=max_bytes,
        too_large_detail=f"文件超过上传大小限制（{max_mb}MB，{max_bytes} bytes）",
    ) as (tmp_dir, tmp_path):
        importer = DocumentImporter()
        result = importer.parse_file(tmp_path)
        if result.get("format") == "text" or result.get("title") == tmp_path.stem:
            result["title"] = safe_original_stem(file.filename)
        content = result["content"] or ""
        doc = KnowledgeService(db).create({
            "title": result["title"],
            "content": content,
            "category": category,
            "doc_type": doc_type,
            "source": source_name,
            "parent_id": parent_id,
        }, auto_index=False)
        if content:
            _ingest_images(db, doc.id, content, base_dir=tmp_dir)
        if content and (doc_type or "") != "folder":
            fmt = _standardize(db, doc.id)
            return _doc_payload(db, doc.id, fmt)
        return _doc_payload(db, doc.id)


# ------------------------------------------------------------------
# Queries
# ------------------------------------------------------------------


# 读接口对所有登录用户开放：售后/测试要在对话里点开引用来源、看知识库原文；
# 写接口（上传/编辑/删除/模板回收站）仍由 require_admin 把关。
@router.get("", response_model=KnowledgeListResponse, dependencies=[Depends(require_auth)])
def list_documents(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    category: Optional[str] = Query(default=None),
    doc_type: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    parent_id: Optional[int] = Query(default=None),
    sort: str = Query(default="updated_desc", pattern="^(updated_asc|updated_desc)$"),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """List knowledge documents with optional filters and updated-time ordering."""
    return KnowledgeService(db).list(
        page=page,
        page_size=page_size,
        category=category,
        parent_id=parent_id,
        doc_type=doc_type,
        status=status,
        sort_order=sort,
    )


@router.post("/polish", dependencies=[Depends(require_auth)])
def polish_document(
    body: PolishRequest,
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """AI 润色：整篇按模板规范化，或仅润色选中片段（selection=true）。"""
    service = KnowledgePolishService(db)
    if body.selection:
        return service.polish_selection(
            body.content, body.doc_type, body.title or "",
            section=(body.section or "").strip(),
        )
    return service.polish(body.content, body.doc_type, body.title or "")


@router.get("/search", dependencies=[Depends(require_auth)])
def search_documents(
    q: str = Query(..., min_length=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    title_only: bool = Query(default=False),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """Search knowledge documents. title_only=true 时仅按文件名匹配（知识库搜索）。"""
    service = KnowledgeService(db)
    if title_only:
        result = service.search_by_title(
            query_text=q, page=page, page_size=page_size,
        )
        result["items"] = [
            KnowledgeResponse.model_validate(doc).model_dump() for doc in result["items"]
        ]
        return result
    return service.search(
        query_text=q, page=page, page_size=page_size,
    )


@router.get("/categories", dependencies=[Depends(require_auth)])
def list_categories(
    db: Session = Depends(get_db_session),
) -> List[str]:
    """List all active document categories."""
    return KnowledgeService(db).list_categories()


@router.get("/tree", response_model=KnowledgeTreeResponse, dependencies=[Depends(require_auth)])
def get_tree(
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """Get full knowledge base folder/document tree."""
    return {"tree": KnowledgeService(db).get_tree()}


# ------------------------------------------------------------------
# Images
# ------------------------------------------------------------------


@router.post("/images", response_model=KnowledgeImageResponse, status_code=201, dependencies=[Depends(require_admin)])
def upload_image(
    file: UploadFile = File(...),
    db: Session = Depends(get_db_session),
) -> Any:
    """上传单张知识库图片（编辑器插入用），返回可访问 URL。"""
    from app.core.upload_staging import read_upload_bytes

    policy = get_upload_policy()
    max_mb = policy["max_image_size_mb"]
    max_bytes = policy["max_image_bytes"]
    data = read_upload_bytes(
        file,
        max_bytes=max_bytes,
        too_large_detail=f"图片过大（最大 {max_mb}MB，{max_bytes} bytes）",
    )
    if not data:
        raise HTTPException(status_code=400, detail="图片内容为空")
    return KnowledgeImageService(db).save_uploaded_image(
        data, file.filename or "image.png", file.content_type,
    )


@router.get("/images/{image_id}")
def get_image(
    image_id: int,
    db: Session = Depends(get_db_session),
) -> Response:
    """流式返回知识库图片字节（本地与 MinIO 统一入口）。"""
    try:
        data, mime = KnowledgeImageService(db).get_bytes(image_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="image not found")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="image data missing")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"image read failed: {exc}")
    return Response(
        content=data,
        media_type=mime,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.post("/images/{image_id}/feedback", status_code=200, dependencies=[Depends(require_auth)])
def feedback_image(
    image_id: int,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """逐图反馈：标记「不相关」以优化后续图片关联。body: { "feedback": "irrelevant" }"""
    feedback = body.get("feedback")
    if feedback != "irrelevant":
        raise HTTPException(status_code=400, detail="feedback 必须为 irrelevant")
    try:
        KnowledgeImageService(db).record_feedback(image_id, feedback)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "image_id": image_id, "feedback": feedback}


@router.get("/templates", dependencies=[Depends(require_admin)])
def get_templates() -> Dict[str, Any]:
    """返回全部知识模板契约（含用户自定义的格式说明/结构项/骨架/示例）。"""
    return {"templates": list_templates()}


@router.put("/templates/{doc_type}", dependencies=[Depends(require_admin)])
def update_template(doc_type: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """编辑某文档类型的格式说明（说明/结构项/骨架/示例均可自定义）。"""
    from app.services.knowledge.template_store import upsert_override
    from app.services.knowledge.templates import get_template, template_to_dict

    try:
        upsert_override(doc_type, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    template = get_template(doc_type)
    if template is None:
        raise HTTPException(status_code=404, detail="template not found")
    return template_to_dict(template, customized=True)


@router.delete("/templates/{doc_type}", dependencies=[Depends(require_admin)])
def reset_template(doc_type: str) -> Dict[str, Any]:
    """删除自定义覆盖，恢复内置格式说明。"""
    from app.services.knowledge.template_store import reset_override
    from app.services.knowledge.templates import get_template, template_to_dict

    reset_override(doc_type)
    template = get_template(doc_type)
    if template is None:
        raise HTTPException(status_code=404, detail="template not found")
    return template_to_dict(template, customized=False)


@router.get("/{doc_id}/sections", dependencies=[Depends(require_auth)])
def get_sections(
    doc_id: int,
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """返回知识条目的分节（章节 + 行号范围），供预览/审核/定位。"""
    try:
        KnowledgeService(db).get(doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    rows = KnowledgeSectionService(db).list(doc_id)
    return {"sections": [KnowledgeSectionService.to_dict(r) for r in rows]}


@router.post("/format/preview", dependencies=[Depends(require_auth)])
def format_preview(body: Dict[str, Any]) -> Dict[str, Any]:
    """不落库：规范化 + 校验，返回「提交后格式」预览。"""
    return KnowledgeFormatService().preview(
        content=body.get("content") or "",
        doc_type=body.get("doc_type"),
        title=body.get("title"),
    )


# ------------------------------------------------------------------
# 索引状态：待办/失败列表 + 管理员重试（审核通过/入库 ≠ 可被检索）
# 注意：静态路径必须声明在 GET /{doc_id} 之前
# ------------------------------------------------------------------


@router.get("/index-issues", dependencies=[Depends(require_admin)])
def list_index_issues(
    state: Optional[str] = Query(default=None, description="pending / failed / indexed；省略为 pending+failed"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """管理员查询索引待办/失败列表（含全局 pending/failed/indexed 计数）。"""
    from app.services.knowledge.index_state_service import KnowledgeIndexStateService

    try:
        return KnowledgeIndexStateService(db).list_issues(
            state=state, page=page, page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{doc_id}/index/retry", dependencies=[Depends(require_admin)])
def retry_document_index(
    doc_id: int,
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    """管理员重试索引：同步使用已存储的文档内容重建索引并返回最新状态。

    - 成功：{ok: true, index_state: "indexed", ...}
    - 失败：HTTP 200，{ok: false, index_state: "failed", index_error: 摘要, attempts+1}
    - 已 indexed：幂等空操作，不重复索引。
    """
    from app.services.knowledge.index_state_service import KnowledgeIndexStateService

    try:
        return KnowledgeIndexStateService(db).retry(doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{doc_id}", response_model=KnowledgeResponse, dependencies=[Depends(require_auth)])
def get_document(
    doc_id: int,
    db: Session = Depends(get_db_session),
) -> Any:
    """Get a single knowledge document by ID."""
    try:
        return KnowledgeService(db).get(doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ------------------------------------------------------------------
# Update
# ------------------------------------------------------------------


@router.put("/{doc_id}", dependencies=[Depends(require_admin)])
def update_document(
    doc_id: int,
    body: KnowledgeUpdate,
    db: Session = Depends(get_db_session),
) -> Any:
    """更新知识条目：内容变更时强制重新规范化 + 校验。"""
    try:
        data = body.model_dump(exclude_unset=True)
        if data.get("content"):
            data["content"] = KnowledgeImageService(db).process_document_images(
                doc_id, data["content"],
            )
        doc = KnowledgeService(db).update(doc_id, data, auto_index=False)
        if (data.get("content") or data.get("doc_type")) and (doc.doc_type or "") != "folder":
            fmt = _standardize(db, doc_id)
            return _doc_payload(db, doc_id, fmt)
        return _doc_payload(db, doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ------------------------------------------------------------------
# Delete
# ------------------------------------------------------------------


@router.delete("/{doc_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_document(
    doc_id: int,
    db: Session = Depends(get_db_session),
):
    """Delete a knowledge document."""
    from sqlalchemy.exc import IntegrityError
    try:
        KnowledgeService(db).delete(doc_id)
        return Response(status_code=204)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="Cannot delete: document has dependencies") from exc
