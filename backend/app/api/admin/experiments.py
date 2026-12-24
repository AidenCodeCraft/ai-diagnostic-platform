"""Admin 模型/版本对比实验 API（PM-N1 模型实验台后端）。

路由前缀 ``/admin/experiments``（完整路径 /api/v1/admin/experiments）。
后台权限：全部端点要求 admin/developer（require_admin_user）。

能力边界（如实说明）：
  - 支持任务类型、候选模型（含 provider/label/prompt_version）、灰度比例与计划启用时间
    （traffic_ratio / enabled_at）以及质量/回归/失败率/P95/成本门禁评估；
  - 同步执行离线对比（Provider.chat）；``POST /{id}/traffic`` 在实验 completed、门禁通过
    且环境开关 ``EXPERIMENT_TRAFFIC_ENABLED=true`` 时才允许启用自动分流，否则 409；
    默认关闭时仅允许离线实验；
  - ``POST /{id}/adopt`` 由管理员显式确认（confirm=true）将已完成且通过的实验胜者采纳为
    默认模型路由（新表 model_routing_adoptions，版本化审计，不自动开启实验灰度）；
    ``POST /adoptions/rollback`` 一键回滚到上一个默认并记录审计；
  - ``resolve_routed_model(db, scene, identity, default_model)`` 在灰度未命中时读取 active
    采纳版本，ChatService 按返回的 provider/model 实际调用 Provider。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, require_admin_user
from app.models import User
from app.services.quality.experiment_service import ExperimentError, ExperimentService

router = APIRouter(prefix="/admin/experiments", tags=["model-experiments"])

_EXPERIMENT_STATUSES = ("pending", "running", "completed", "failed")


def _handle(exc: ExperimentError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("")
@router.get("/", include_in_schema=False)
def list_experiments(
    status: Optional[str] = Query(default=None, description="pending/running/completed/failed"),
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),  # noqa: ARG001
) -> Dict[str, Any]:
    if status is not None and status not in _EXPERIMENT_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=f"无效的 status：{status!r}（可选：{', '.join(_EXPERIMENT_STATUSES)}）",
        )
    return ExperimentService(db).list(status=status)


@router.post("", status_code=201)
@router.post("/", status_code=201, include_in_schema=False)
def create_experiment(
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),
) -> Dict[str, Any]:
    try:
        return ExperimentService(db).create(
            name=body.get("name"),
            description=body.get("description"),
            models=body.get("models"),
            variants=body.get("variants"),
            sample_ids=body.get("sample_ids"),
            sample_count=body.get("sample_count"),
            prompt_version=body.get("prompt_version"),
            scene=body.get("scene"),
            task_type=body.get("task_type"),
            traffic_ratio=body.get("traffic_ratio"),
            enabled_at=body.get("enabled_at"),
            baseline_pass_rate=body.get("baseline_pass_rate"),
            min_pass_rate=body.get("min_pass_rate"),
            max_failure_rate=body.get("max_failure_rate"),
            max_p95_latency_ms=body.get("max_p95_latency_ms"),
            max_cost_per_sample=body.get("max_cost_per_sample"),
            gates=body.get("gates"),
            created_by=user.id,
        )
    except ExperimentError as exc:
        raise _handle(exc) from exc


@router.get("/adoptions/current")
def get_current_adoption(
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """当前生效的默认采用版本、可采纳实验、回滚摘要与审计历史。"""
    return ExperimentService(db).get_adoption_state()


@router.post("/adoptions/rollback")
def rollback_adoption(
    request: Request,
    body: Optional[Dict[str, Any]] = None,  # noqa: ARG001 - 回滚可选带 confirm
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),
) -> Dict[str, Any]:
    """回滚当前 active 采用版本到上一个 active 默认（历史版本或基线）。"""
    try:
        return ExperimentService(db).rollback_adoption(operator=user, request=request)
    except ExperimentError as exc:
        raise _handle(exc) from exc


@router.post("/{experiment_id}/adopt")
def adopt_experiment_winner(
    experiment_id: int,
    request: Request,
    body: Optional[Dict[str, Any]] = None,
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),
) -> Dict[str, Any]:
    """显式采纳实验胜者为默认模型路由：{confirm: true, variant_id?, note?}。"""
    payload = body if isinstance(body, dict) else {}
    try:
        return ExperimentService(db).adopt(
            experiment_id,
            confirm=payload.get("confirm"),
            variant_id=payload.get("variant_id"),
            note=payload.get("note"),
            operator=user,
            request=request,
        )
    except ExperimentError as exc:
        raise _handle(exc) from exc


@router.get("/{experiment_id}")
def get_experiment(
    experiment_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),  # noqa: ARG001
) -> Dict[str, Any]:
    try:
        return ExperimentService(db).get(experiment_id)
    except ExperimentError as exc:
        raise _handle(exc) from exc


@router.post("/{experiment_id}/run")
def run_experiment(
    experiment_id: int,
    body: Optional[Dict[str, Any]] = None,  # noqa: ARG001 - body 可选；不改已选样本
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """同步执行剩余变体；completed 的实验幂等直接返回详情。

    请求体可为空或 {sample_count?}，均不会改变创建时已固化的样本集合。
    """
    try:
        return ExperimentService(db).run(experiment_id)
    except ExperimentError as exc:
        raise _handle(exc) from exc


@router.post("/{experiment_id}/traffic")
def set_experiment_traffic(
    experiment_id: int,
    body: Dict[str, Any],
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),  # noqa: ARG001
) -> Dict[str, Any]:
    """启用/停用实验灰度：{enabled: bool, enabled_at?: ISO8601}。

    enabled=True 仅当实验 completed 且 gate_result.passed=True，否则 409；
    未到 enabled_at 时 traffic_enabled 可为 true（计划已启用）但 traffic_effective=false。
    """
    try:
        return ExperimentService(db).set_traffic(
            experiment_id,
            enabled=body.get("enabled"),
            enabled_at=body.get("enabled_at"),
        )
    except ExperimentError as exc:
        raise _handle(exc) from exc


@router.delete("/{experiment_id}", status_code=204, response_class=Response)
def delete_experiment(
    experiment_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(require_admin_user),  # noqa: ARG001
) -> Response:
    try:
        ExperimentService(db).delete(experiment_id)
    except ExperimentError as exc:
        raise _handle(exc) from exc
    return Response(status_code=204)
