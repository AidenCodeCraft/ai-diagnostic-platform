"""后台管理「日志」页：查看用户对话内容。

- 列表：用户名 / 对话标题 / LLM 模型 / 对话状态（进行中·已弃用）/ 最近对话时间 / 是否有附件
- 详情：按左右气泡展示消息；附件可下载、图片可放大下载
- 删除：仅当系统参数 allow_session_hard_delete=true 时才允许物理删除

用户在对话界面删除会话只做软删除（is_deleted=true），本模块仍能看到。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_module_access
from app.models import ChatImageUpload, ChatMessage, ChatSession, Log, User
from app.services.chat.chat_service import ChatService
from app.services.diagnostics.log_storage import LogStorage, LogStorageError
from app.services.system.system_config import get_system_config

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/conversations",
    tags=["admin"],
    dependencies=[Depends(require_module_access("runtime"))],
)

_ATTACHMENT_RE = re.compile(r"\[上传文件:\s*(.+?)\]")


def _iso_utc(value: Optional[datetime]) -> Optional[str]:
    """把数据库里的时间统一序列化成显式 UTC（ISO8601，带 +00:00）。

    库里 ``created_at`` / ``updated_at`` 是 ``timestamp without time zone``，
    写入时用的都是 ``datetime.now(timezone.utc)``，也就是 naive UTC。
    这里补上 ``tzinfo=UTC``，让前端无需猜时区即可换算北京时间。
    """
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def _attachment_names(content: Optional[str]) -> List[str]:
    """从消息正文解析 `[上传文件: a.log (12.0 MB), b.txt (1 KB)]` 中的文件名。"""
    if not content:
        return []
    names: List[str] = []
    for block in _ATTACHMENT_RE.findall(content):
        for part in block.split(","):
            part = part.strip()
            if not part:
                continue
            name = re.sub(r"\s*\([^)]*\)\s*$", "", part).strip()
            if name:
                names.append(name)
    return names


def _serialize_session(
    session: ChatSession,
    username: Optional[str],
    last_message_at,
    has_attachment: bool,
    message_count: int,
    failed_message_count: int = 0,
) -> Dict[str, Any]:
    last_active = last_message_at or session.updated_at or session.created_at
    return {
        "id": session.id,
        "user_id": session.user_id,
        "username": username or "未知用户",
        "title": session.title or "（无标题）",
        "model": session.model or "",
        "is_deleted": bool(session.is_deleted),
        "status": "deleted" if session.is_deleted else "active",
        "status_label": "已弃用" if session.is_deleted else "进行中",
        "has_attachment": bool(has_attachment),
        "message_count": message_count,
        # 该会话中「回答生成失败」的消息数（可与角标口径对齐，便于定位待处理内容）
        "failed_message_count": int(failed_message_count or 0),
        "last_active_at": _iso_utc(last_active),
        "created_at": _iso_utc(session.created_at),
    }


def _log_reference(log: Log) -> Dict[str, Any]:
    return {
        "log_id": log.id,
        "filename": log.filename,
        "size": log.size,
        "status": log.status,
        "created_at": _iso_utc(log.created_at),
    }


def _serialize_message(msg: ChatMessage, logs_by_id: Dict[int, Log]) -> Dict[str, Any]:
    image_ids = msg.image_ids if isinstance(msg.image_ids, list) else []
    attachment_log = logs_by_id.get(msg.log_id) if msg.log_id else None
    return {
        "id": msg.id,
        "role": msg.role,
        "content": msg.content or "",
        "sources": msg.sources or [],
        "thinking": msg.thinking or None,
        "status": msg.status or "ok",
        "error_message": msg.error_message,
        "image_ids": [int(v) for v in image_ids if isinstance(v, int)],
        "attachment_names": _attachment_names(msg.content),
        "attachment": _log_reference(attachment_log) if attachment_log else None,
        "created_at": _iso_utc(msg.created_at),
    }


@router.get("")
def list_conversations(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: Optional[str] = Query(None, description="按标题或用户名模糊搜索"),
    status: Optional[str] = Query(None, description="active / deleted"),
    user_id: Optional[int] = Query(None),
    db: Session = Depends(get_db_session),
) -> Dict[str, Any]:
    query = db.query(ChatSession)
    if status == "active":
        query = query.filter(ChatSession.is_deleted.is_(False))
    elif status == "deleted":
        query = query.filter(ChatSession.is_deleted.is_(True))
    if user_id:
        query = query.filter(ChatSession.user_id == user_id)
    if keyword:
        like = f"%{keyword.strip()}%"
        matched_user_ids = [
            row[0] for row in db.query(User.id).filter(User.username.ilike(like)).all()
        ]
        conditions = [ChatSession.title.ilike(like)]
        if matched_user_ids:
            conditions.append(ChatSession.user_id.in_(matched_user_ids))
        query = query.filter(or_(*conditions))

    total = query.count()
    sessions = (
        query.order_by(ChatSession.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    session_ids = [s.id for s in sessions]
    usernames: Dict[int, str] = {}
    owner_ids = [s.user_id for s in sessions if s.user_id]
    if owner_ids:
        for uid, name in (
            db.query(User.id, User.username).filter(User.id.in_(owner_ids)).all()
        ):
            usernames[uid] = name

    last_times: Dict[int, Any] = {}
    attachment_sessions: set = set()
    counts: Dict[int, int] = {}
    failed_counts: Dict[int, int] = {}
    if session_ids:
        rows = (
            db.query(
                ChatMessage.session_id,
                func.max(ChatMessage.created_at),
                func.count(ChatMessage.id),
            )
            .filter(ChatMessage.session_id.in_(session_ids))
            .group_by(ChatMessage.session_id)
            .all()
        )
        for sid, last_at, cnt in rows:
            last_times[sid] = last_at
            counts[sid] = int(cnt)
        for (sid,) in (
            db.query(ChatMessage.session_id)
            .filter(
                ChatMessage.session_id.in_(session_ids),
                ChatMessage.content.ilike("%[上传文件:%"),
            )
            .distinct()
            .all()
        ):
            attachment_sessions.add(sid)
        for (sid,) in (
            db.query(ChatMessage.session_id)
            .filter(
                ChatMessage.session_id.in_(session_ids),
                ChatMessage.log_id.isnot(None),
            )
            .distinct()
            .all()
        ):
            attachment_sessions.add(sid)
        for sid, cnt in (
            db.query(ChatMessage.session_id, func.count(ChatMessage.id))
            .filter(
                ChatMessage.session_id.in_(session_ids),
                ChatMessage.status == "failed",
            )
            .group_by(ChatMessage.session_id)
            .all()
        ):
            failed_counts[sid] = int(cnt)

    items = [
        _serialize_session(
            s,
            usernames.get(s.user_id) if s.user_id else None,
            last_times.get(s.id),
            s.id in attachment_sessions,
            counts.get(s.id, 0),
            failed_counts.get(s.id, 0),
        )
        for s in sessions
    ]
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        # 本次查询的数据快照时间（UTC ISO 串）。与「运行监控」的 generated_at、
        # 黄金集的 snapshot_at 同源同格式，前端统一按本地时区格式化为
        # YYYY-MM-DD HH:mm:ss 展示。
        "snapshot_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/failed-count")
def failed_message_count(db: Session = Depends(get_db_session)) -> Dict[str, Any]:
    """「对话内容」菜单角标的取值来源：失败的消息条数。

    口径说明（与前端角标的触发/消除条件一一对应）：

    * **统计对象**：``chat_messages.status == 'failed'`` 的消息
      （回答生成失败/超时，用户可在对话界面点重试），且所属会话未被软删除。
    * **触发**：一旦某条回答落库为 failed，计数 +1，角标在 60 秒轮询内出现。
    * **消除**：用户在对话界面重试成功（该消息 status 回到 ok）或会话被弃用/删除，
      计数自动 -1；计数为 0 时角标隐藏（不置灰、不显示 0）。
    * **不统计**：``analyses`` 里的失败分析任务 —— 那是「运行监控」的预处理链口径，
      与本页列表（会话维度）无关，历史上误接在本角标上才会出现「有数字但列表里
      找不到对应内容」。
    """
    total = (
        db.query(func.count(ChatMessage.id))
        .join(ChatSession, ChatSession.id == ChatMessage.session_id)
        .filter(
            ChatMessage.status == "failed",
            ChatSession.is_deleted.is_(False),
        )
        .scalar()
        or 0
    )
    return {"total": int(total)}


@router.get("/{session_id}")
def get_conversation(
    session_id: int, db: Session = Depends(get_db_session)
) -> Dict[str, Any]:
    session = db.query(ChatSession).filter(ChatSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="conversation not found")
    username = None
    if session.user_id:
        user = db.query(User).filter(User.id == session.user_id).first()
        username = user.username if user else None

    messages = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
        .all()
    )
    log_ids = [m.log_id for m in messages if m.log_id]
    logs_by_id: Dict[int, Log] = {}
    if log_ids:
        for log in db.query(Log).filter(Log.id.in_(log_ids)).all():
            logs_by_id[log.id] = log

    image_ids: List[int] = []
    for m in messages:
        if isinstance(m.image_ids, list):
            image_ids.extend(int(v) for v in m.image_ids if isinstance(v, int))
    images: List[Dict[str, Any]] = []
    if image_ids:
        for img in (
            db.query(ChatImageUpload).filter(ChatImageUpload.id.in_(image_ids)).all()
        ):
            images.append(
                {
                    "id": img.id,
                    "filename": img.filename,
                    "mime": img.mime,
                    "size_bytes": img.size_bytes,
                    "status": img.status,
                    "url": f"/api/v1/admin/conversations/{session_id}/images/{img.id}/file",
                }
            )

    config = get_system_config()
    return {
        "session": _serialize_session(
            session,
            username,
            messages[-1].created_at if messages else None,
            any(_attachment_names(m.content) or m.log_id for m in messages),
            len(messages),
        ),
        "messages": [_serialize_message(m, logs_by_id) for m in messages],
        "images": images,
        "hard_delete_allowed": bool(config.get("allow_session_hard_delete")),
    }


@router.get("/{session_id}/attachments/{log_id}/file")
def download_attachment(
    session_id: int, log_id: int, db: Session = Depends(get_db_session)
) -> Response:
    """下载会话中上传的日志文件（后台管理，无需文件归属校验）。"""
    msg = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session_id, ChatMessage.log_id == log_id)
        .first()
    )
    if not msg:
        raise HTTPException(status_code=404, detail="attachment not found")
    log = db.query(Log).filter(Log.id == log_id).first()
    if not log:
        raise HTTPException(status_code=404, detail="log not found")
    reference = str(log.file_path or "")
    try:
        data = LogStorage().materialize(reference).read_bytes()
    except (LogStorageError, FileNotFoundError, OSError) as exc:
        logger.warning("[admin] attachment download failed log=%s: %s", log_id, exc)
        raise HTTPException(status_code=404, detail="附件文件不存在或已被清理")
    filename = quote(log.filename or "log.txt", safe="")
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.get("/{session_id}/images/{image_id}/file")
def download_image(
    session_id: int, image_id: int, db: Session = Depends(get_db_session)
) -> Response:
    """读取会话中的截图原图（后台管理可查看他人上传的图片）。"""
    record = db.query(ChatImageUpload).filter(ChatImageUpload.id == image_id).first()
    if not record or not record.storage_ref:
        raise HTTPException(status_code=404, detail="image not found")
    try:
        data = LogStorage().materialize(record.storage_ref).read_bytes()
    except (LogStorageError, FileNotFoundError, OSError) as exc:
        logger.warning("[admin] image read failed image=%s: %s", image_id, exc)
        raise HTTPException(status_code=404, detail="图片文件不存在或已被清理")
    return Response(content=data, media_type=record.mime or "application/octet-stream")


@router.delete("/{session_id}", status_code=204)
def delete_conversation(
    session_id: int, db: Session = Depends(get_db_session)
) -> Response:
    """物理删除对话。

    两条前置条件（前端禁用按钮只是体验优化，服务端必须独立校验）：
    1. 系统参数 ``allow_session_hard_delete=true``；
    2. 对话必须已由用户在对话界面删除（``is_deleted=true``），进行中的对话不允许直接删，
       否则会绕过用户的删除意图把在用对话清掉。
    """
    config = get_system_config()
    if not config.get("allow_session_hard_delete"):
        raise HTTPException(
            status_code=403,
            detail="系统参数未开启「允许删除对话」，当前仅支持将对话标记为已弃用",
        )

    session = (
        db.query(ChatSession).filter(ChatSession.id == session_id).first()
    )
    if not session:
        raise HTTPException(status_code=404, detail="conversation not found")
    if not session.is_deleted:
        raise HTTPException(
            status_code=409,
            detail="该对话仍在进行中，只有用户在对话界面删除（已弃用）后才能物理删除",
        )

    try:
        ChatService(db).hard_delete_session(session_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="conversation not found")
    except IntegrityError as exc:
        db.rollback()
        logger.warning(
            "[admin] conversation hard delete blocked id=%s: %s", session_id, exc
        )
        raise HTTPException(
            status_code=409, detail="该对话仍被其他数据引用，无法删除"
        )
    logger.info("[admin] conversation hard deleted id=%s", session_id)
    return Response(status_code=204)
