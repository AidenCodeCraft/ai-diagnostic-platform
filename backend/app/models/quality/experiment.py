"""模型/提示词版本对比实验（A/B 评分与成本对比）。"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Text

from app.database.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ModelExperiment(Base):
    __tablename__ = "model_experiments"

    id = Column(Integer, primary_key=True)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)
    # 任务类型：log_diagnosis / screenshot_ocr / knowledge_qa
    scene = Column(String(40), nullable=False, default="knowledge_qa", index=True)
    sample_ids = Column(JSON, nullable=True)
    status = Column(String(20), nullable=False, default="pending", index=True)
    total_samples = Column(Integer, nullable=False, default=0)
    # 灰度规划字段：仅当门禁通过且管理员显式启用时才允许分配流量。
    traffic_ratio = Column(Integer, nullable=False, default=100)
    baseline_pass_rate = Column(Float, nullable=True)
    min_pass_rate = Column(Float, nullable=False, default=0.80)
    max_failure_rate = Column(Float, nullable=False, default=0.20)
    max_p95_latency_ms = Column(Float, nullable=True)
    max_cost_per_sample = Column(Float, nullable=True)
    gate_passed = Column(Boolean, nullable=True)
    gate_reason = Column(Text, nullable=True)
    traffic_enabled = Column(Boolean, nullable=False, default=False)
    enabled_at = Column(DateTime, nullable=True)
    stopped_at = Column(DateTime, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class ModelExperimentVariant(Base):
    __tablename__ = "model_experiment_variants"

    id = Column(Integer, primary_key=True)
    experiment_id = Column(
        Integer, ForeignKey("model_experiments.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    label = Column(String(120), nullable=True)
    provider = Column(String(64), nullable=True)
    model = Column(String(120), nullable=False)
    prompt_version = Column(String(64), nullable=True)
    status = Column(String(20), nullable=False, default="pending")
    completed_count = Column(Integer, nullable=False, default=0)
    passed_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    error_count = Column(Integer, nullable=False, default=0)
    avg_latency_ms = Column(Float, nullable=True)
    total_tokens = Column(Integer, nullable=True)
    estimated_cost = Column(Float, nullable=True)
    metrics = Column(JSON, nullable=True)
    results = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class ModelRoutingAdoption(Base):
    """管理员显式采纳实验胜者为默认模型路由的版本化记录。

    - 每个版本保存采用的实验/胜者 provider/model/prompt_version/scene、被替换的
      旧默认快照、操作者与时间；绝不保存 API Key 等密钥。
    - status: active（当前生效）/ superseded（被更新的采纳版本取代）/ rolled_back
      （被显式回滚）；任一时刻至多一个 active。
    """

    __tablename__ = "model_routing_adoptions"

    id = Column(Integer, primary_key=True)
    experiment_id = Column(
        Integer, ForeignKey("model_experiments.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    experiment_name = Column(String(160), nullable=True)
    variant_id = Column(Integer, nullable=True)
    provider = Column(String(64), nullable=True)
    model = Column(String(120), nullable=False)
    prompt_version = Column(String(64), nullable=True)
    scene = Column(String(40), nullable=True, index=True)
    status = Column(String(20), nullable=False, default="active", index=True)
    # 采用的完整快照（实验 id、胜者指标、门禁结果、场景等，不可变审计证据）。
    snapshot = Column(JSON, nullable=True)
    # 被替换的旧默认快照（kind=baseline 或 adoption + adoption_id）。
    previous = Column(JSON, nullable=True)
    previous_adoption_id = Column(Integer, nullable=True)
    note = Column(Text, nullable=True)
    operator_id = Column(Integer, nullable=True)
    operator_name = Column(String(80), nullable=True)
    adopted_at = Column(DateTime, default=_utcnow)
    ended_at = Column(DateTime, nullable=True)
    ended_by_id = Column(Integer, nullable=True)
    ended_by_name = Column(String(80), nullable=True)
