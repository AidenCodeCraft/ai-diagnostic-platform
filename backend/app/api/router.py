"""Aggregate all API routers by functional domain."""

from fastapi import APIRouter, Depends

from app.api.deps import require_admin, require_auth, require_module_access

# ── Auth ─────────────────────────────────────────────────────
from app.api.auth import router as auth_router
from app.api.auth.api_keys import router as api_keys_router

# ── Admin ────────────────────────────────────────────────────
from app.api.admin import router as admin_router
from app.api.admin.users import router as users_router
from app.api.admin.token_usage import router as token_usage_router
from app.api.admin.conversations import router as admin_conversations_router
from app.api.admin.feedback_review import router as feedback_review_router
from app.api.admin.experiments import router as experiments_router
from app.api.admin.regression_failures import router as regression_failures_router
from app.api.admin.operations import router as operations_router
from app.api.admin.knowledge_ops import router as knowledge_ops_router
from app.api.admin.knowledge_candidates import router as admin_knowledge_candidates_router

# ── Chat ─────────────────────────────────────────────────────
from app.api.chat.chat_sessions import router as chat_sessions_router
from app.api.chat.agents import router as agents_router
from app.api.chat.agent_tasks import router as agent_tasks_router
from app.api.chat.function_calling import router as function_calling_router
from app.api.chat.images import router as images_router
from app.api.chat.feedback import router as feedback_router

# ── Diagnostics ──────────────────────────────────────────────
from app.api.diagnostics.logs import router as logs_router
from app.api.diagnostics.parser import router as parser_router
from app.api.diagnostics.parsing import router as parsing_router
from app.api.diagnostics.analyses import router as analyses_router

# ── Knowledge ────────────────────────────────────────────────
from app.api.knowledge import router as knowledge_router
from app.api.knowledge.vector import router as vector_router

# ── Quality（黄金集标注 / 三级审核 / 回归导出） ──────────────
from app.api.quality import router as quality_router

# ── System ───────────────────────────────────────────────────
from app.api.system.client_logs import router as client_logs_router
from app.api.system.dashboard import router as dashboard_router
from app.api.system.search import router as search_router
from app.api.system.upload_policy import router as upload_policy_router

# ── User workspace（个人收藏 / 诊断任务 / 结论卡 / 快捷动作 / 证据） ──
from app.api.workspace import router as workspace_router
from app.api.workspace_knowledge_candidates import (
    router as workspace_knowledge_candidates_router,
)
from app.api.mobile_handoff import router as mobile_handoff_router


api_router = APIRouter()

# Auth
api_router.include_router(auth_router)
api_router.include_router(api_keys_router)

# Admin
api_router.include_router(admin_router)
api_router.include_router(experiments_router)
api_router.include_router(regression_failures_router)
api_router.include_router(operations_router)
api_router.include_router(knowledge_ops_router)
# 以下三个路由组用细粒度权限取代 require_admin：角色默认档位（admin/developer）照旧全通，
# 而普通账号只有在「用户管理 → 权限」里被单独加授后才能访问 —— 这就是权限配置的生效点。
api_router.include_router(users_router, dependencies=[Depends(require_module_access("ops"))])
api_router.include_router(
    token_usage_router, dependencies=[Depends(require_module_access("ops"))]
)
api_router.include_router(
    admin_conversations_router, dependencies=[Depends(require_module_access("runtime"))]
)
# 知识候选审核组归「内容与质量」模块：GET=quality.read / POST=quality.create
# （admin/developer 默认全通；普通账号需在权限配置里显式加授）
api_router.include_router(
    admin_knowledge_candidates_router,
    dependencies=[Depends(require_module_access("quality"))],
)
# 反馈审核组里 POST 全是「通过/驳回/校验」这类修改语义，按 update 判权
api_router.include_router(
    feedback_review_router,
    dependencies=[Depends(require_module_access("quality", post_action="update"))],
)

# Chat
api_router.include_router(chat_sessions_router)
api_router.include_router(agents_router)
api_router.include_router(agent_tasks_router)
api_router.include_router(function_calling_router)
api_router.include_router(images_router, dependencies=[Depends(require_auth)])
api_router.include_router(feedback_router, dependencies=[Depends(require_auth)])

# Diagnostics（日志/解析/分析/报告均需登录）
api_router.include_router(logs_router, dependencies=[Depends(require_auth)])
api_router.include_router(parser_router, dependencies=[Depends(require_auth)])
api_router.include_router(parsing_router, dependencies=[Depends(require_auth)])
api_router.include_router(analyses_router, dependencies=[Depends(require_auth)])

# Knowledge
api_router.include_router(knowledge_router)
api_router.include_router(vector_router)

# Quality（黄金集：登录即可标注；审核权限由 review_policy 按角色决定）
api_router.include_router(quality_router)

# System（客户端日志上报：登录用户即可，服务端按用户限流；其余管理域仅 admin / developer）
api_router.include_router(client_logs_router)
api_router.include_router(dashboard_router, dependencies=[Depends(require_admin)])
api_router.include_router(search_router, dependencies=[Depends(require_admin)])
api_router.include_router(upload_policy_router)
api_router.include_router(workspace_router, dependencies=[Depends(require_auth)])
api_router.include_router(
    workspace_knowledge_candidates_router, dependencies=[Depends(require_auth)]
)
api_router.include_router(mobile_handoff_router, dependencies=[Depends(require_auth)])
