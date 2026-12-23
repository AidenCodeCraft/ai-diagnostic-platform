"""黄金集检索回归的共享夹具。

数据来源（按优先级）：
  1. 环境变量 GOLDEN_SAMPLES_FILE 指向的 JSON（结构同 GoldenSampleService.export_approved() 的输出）；
  2. 数据库里 status=approved 的样本（本地/预发环境）；
  3. 都没有 → 整个目录 skip，CI 不会因为「还没标样本」而变红。

设计约束：
  - 只调用检索层，不调用 LLM —— 快检零成本、结果确定；
  - 阈值可被环境变量覆盖（REGRESSION_RECALL_AT_5 等），但**下调阈值必须单独提交**。
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List

import pytest


def _load_from_file() -> List[Dict[str, Any]]:
    path = os.getenv("GOLDEN_SAMPLES_FILE")
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    return payload.get("items", payload if isinstance(payload, list) else [])


def _load_from_db() -> List[Dict[str, Any]]:
    try:
        from app.database import session as session_module
        from app.services.quality import GoldenSampleService

        db = session_module.create_session()
        try:
            return GoldenSampleService(db).export_approved()
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - 库不可用视作没有样本
        return []


@pytest.fixture(scope="session")
def golden_samples() -> List[Dict[str, Any]]:
    samples = _load_from_file() or _load_from_db()
    if not samples:
        pytest.skip(
            "暂无 approved 黄金样本（GOLDEN_SAMPLES_FILE 未设置且库中为空）；"
            "请先在对话界面标注并通过审核"
        )
    return samples


@pytest.fixture(scope="session")
def thresholds() -> Dict[str, float]:
    """检索侧门槛，取自 `regression_service`（单一事实来源）。

    以前这里写死字面量、与 `DEFAULT_GATES` 靠注释约定同值，两处一旦漂移就会出现
    「CI 绿、夜间任务红」这种最难查的分歧。环境变量仍可覆盖，用于临时诊断。
    """
    from app.services.quality.regression_service import gate_with_env_override

    return {
        "recall_at_5": gate_with_env_override("recall_at_5"),
        "mrr": gate_with_env_override("mrr"),
    }


@pytest.fixture(scope="session")
def generation_thresholds() -> Dict[str, float]:
    """生成侧回归的门槛（结论分支准确率）。

    起始值按现有 approved 集的实测值定，并且**只允许上调**：这套指标
    在样本很少时天然接近 1.0，一上来就把门槛钉在 0.95 会让真正的问题
    （正样本掉进追问分支）被概括成一个数字。正样本的严格断言另有用例。

    `negative_rejection_accuracy` 单独设门槛，固定为 1.0 且不随环境变量放宽：
    负样本被「技术性作答」是本系统最严重的失效形态 —— 用户会拿到一段语气
    笃定、内容无据的诊断，比直接拒答危险得多。这条闸门不容许任何折扣。
    """
    from app.services.quality.regression_service import gate_with_env_override

    return {
        "conclusion_accuracy": gate_with_env_override("conclusion_accuracy"),
        "negative_rejection_accuracy": 1.0,
    }
