"""细粒度权限：角色默认档位 + 单用户额外配置，合并得出最终生效权限。

设计口径（与后台管理侧栏三组模块一一对应）：

* 模块：``runtime``（诊断运行）/ ``quality``（内容与质量）/ ``ops``（平台运维）
* 动作：``read`` 查看 / ``create`` 新增 / ``update`` 修改 / ``delete`` 删除

合并/覆盖逻辑：
1. 角色是**默认权限的来源**，``ROLE_DEFAULT_PERMISSIONS[role]`` 给出每个模块×动作的默认值；
2. 用户的 ``extra`` 只记录**与角色默认不同**的格子（``True`` 加授、``False`` 收回），
   逐格覆盖默认值，未出现的格子沿用角色默认；
3. ``developer`` 为超级角色，始终全权，``extra`` 对它不生效（避免把自己锁在门外）。

因此「角色默认 ∪ 用户额外」不是简单并集，而是「以角色默认为底、用户逐格覆盖」，
既能加授也能收回，且改角色时用户未显式覆盖的格子会自动跟随新角色。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

# ── 维度定义（前端权限配置界面直接渲染这三组） ──────────────────────────
MODULES: List[Dict[str, str]] = [
    {"key": "runtime", "label": "诊断运行", "description": "对话内容、运行监控"},
    {"key": "quality", "label": "内容与质量", "description": "用户反馈、质量统计、黄金集"},
    {
        "key": "ops",
        "label": "平台运维",
        "description": "用户管理、费用、操作审计、系统配置、关于系统",
    },
]

ACTIONS: List[Dict[str, str]] = [
    {"key": "read", "label": "查看"},
    {"key": "create", "label": "新增"},
    {"key": "update", "label": "修改"},
    {"key": "delete", "label": "删除"},
]

MODULE_KEYS: Tuple[str, ...] = tuple(m["key"] for m in MODULES)
ACTION_KEYS: Tuple[str, ...] = tuple(a["key"] for a in ACTIONS)

#: 超级角色，永远全权且不可被额外配置收回
SUPER_ROLE = "developer"

_ALL = {module: {action: True for action in ACTION_KEYS} for module in MODULE_KEYS}
_NONE = {module: {action: False for action in ACTION_KEYS} for module in MODULE_KEYS}


def _matrix(**modules: Dict[str, bool]) -> Dict[str, Dict[str, bool]]:
    """按「模块→动作」构造完整的权限矩阵，未点明的格子取 False。"""
    base = {module: {action: False for action in ACTION_KEYS} for module in MODULE_KEYS}
    for module, actions in modules.items():
        if module in base:
            base[module].update({k: bool(v) for k, v in actions.items() if k in ACTION_KEYS})
    return base


ROLE_DEFAULT_PERMISSIONS: Dict[str, Dict[str, Dict[str, bool]]] = {
    # developer：全权
    "developer": _ALL,
    # admin：诊断运行与内容与质量全权；平台运维可查看/新增/修改，但不可删除（与后端
    # require_developer 的「删除用户」限制一致）
    "admin": _matrix(
        runtime={"read": True, "create": True, "update": True, "delete": True},
        quality={"read": True, "create": True, "update": True, "delete": True},
        ops={"read": True, "create": True, "update": True, "delete": False},
    ),
    # engineer / user 及历史遗留角色：后台默认不可见，需由管理员逐项加授
    "engineer": _NONE,
    "user": _NONE,
}


def role_defaults(role: Optional[str]) -> Dict[str, Dict[str, bool]]:
    """取某角色的默认权限矩阵（未知角色按全 False 处理）。"""
    matrix = ROLE_DEFAULT_PERMISSIONS.get((role or "").strip().lower())
    if matrix is None:
        return {module: dict(actions) for module, actions in _NONE.items()}
    return {module: dict(actions) for module, actions in matrix.items()}


def normalize_extra(raw: Any) -> Dict[str, Dict[str, bool]]:
    """把数据库里的自由 JSON 收敛成合法形状：只保留已知模块/动作，值强制 bool。

    形状不对、多余键、非布尔值一律丢弃，保证下游 ``effective`` 永远不会越界。
    """
    result: Dict[str, Dict[str, bool]] = {}
    if not isinstance(raw, dict):
        return result
    for module in MODULE_KEYS:
        cell = raw.get(module)
        if not isinstance(cell, dict):
            continue
        picked = {action: bool(cell[action]) for action in ACTION_KEYS if action in cell}
        if picked:
            result[module] = picked
    return result


def effective_permissions(
    role: Optional[str],
    extra: Any = None,
) -> Dict[str, Dict[str, bool]]:
    """最终生效权限 = 角色默认（底）+ 用户额外配置（逐格覆盖）。"""
    effective = role_defaults(role)
    if (role or "").strip().lower() == SUPER_ROLE:
        return effective
    for module, actions in normalize_extra(extra).items():
        effective[module].update(actions)
    return effective


def has_permission(
    role: Optional[str],
    extra: Any,
    module: str,
    action: str,
) -> bool:
    """判定是否拥有某个模块×动作的权限。未知模块/动作直接 False。"""
    if module not in MODULE_KEYS or action not in ACTION_KEYS:
        return False
    return bool(effective_permissions(role, extra)[module][action])


def diff_from_role(
    role: Optional[str],
    effective: Dict[str, Dict[str, bool]],
) -> Dict[str, Dict[str, bool]]:
    """把完整矩阵折算成「与角色默认不同的格子」——只有这些才需要落库。"""
    defaults = role_defaults(role)
    extra: Dict[str, Dict[str, bool]] = {}
    for module in MODULE_KEYS:
        cell: Dict[str, bool] = {}
        for action in ACTION_KEYS:
            if bool(effective[module][action]) != bool(defaults[module][action]):
                cell[action] = bool(effective[module][action])
        if cell:
            extra[module] = cell
    return extra


def summarize(
    role: Optional[str],
    extra: Any = None,
) -> Dict[str, Any]:
    """生成「权限」列的摘要：几项在前端一眼可读。"""
    normalized = normalize_extra(extra)
    effective = effective_permissions(role, normalized)
    base = role_defaults(role)
    granted = sum(1 for m in MODULE_KEYS for a in ACTION_KEYS if effective[m][a])
    total = len(MODULE_KEYS) * len(ACTION_KEYS)
    # 与角色默认**逐格比对**得出加授/收回数量：即使存了与默认相同的值也不算改动，
    # 这样改角色后未被显式覆盖的格子始终显示为「角色默认」。
    added = sum(
        1
        for m in MODULE_KEYS
        for a in ACTION_KEYS
        if effective[m][a] and not base[m][a]
    )
    removed = sum(
        1
        for m in MODULE_KEYS
        for a in ACTION_KEYS
        if base[m][a] and not effective[m][a]
    )
    if (role or "").strip().lower() == SUPER_ROLE:
        label = "全部权限"
    elif granted == 0:
        label = "无后台权限"
    elif granted == total:
        label = "全部权限"
    elif added == 0 and removed == 0:
        label = "角色默认"
    elif added and removed:
        label = f"角色默认（+{added} / -{removed}）"
    elif added:
        label = f"角色默认 +{added}"
    else:
        label = f"角色默认 -{removed}"
    return {
        "granted": granted,
        "total": total,
        "added": added,
        "removed": removed,
        "label": label,
        "customized": bool(added or removed),
    }


def matrix_payload(
    role: Optional[str],
    extra: Any = None,
) -> Dict[str, Any]:
    """权限配置界面所需的完整载荷（只读聚合，供 GET 端点直接返回）。"""
    normalized = normalize_extra(extra)
    return {
        "user_id": None,
        "role": role,
        "modules": MODULES,
        "actions": ACTIONS,
        "role_defaults": role_defaults(role),
        "extra": normalized,
        "effective": effective_permissions(role, normalized),
        "summary": summarize(role, normalized),
        "editable": (role or "").strip().lower() != SUPER_ROLE,
    }


def permission_keys() -> Iterable[Tuple[str, str]]:
    """遍历全部「模块×动作」键位（测试与校验用）。"""
    for module in MODULE_KEYS:
        for action in ACTION_KEYS:
            yield module, action


def granted_keys(role: Optional[str], extra: Any = None) -> Set[Tuple[str, str]]:
    """已授权键位集合（便捷判定/测试用）。"""
    effective = effective_permissions(role, extra)
    return {(m, a) for m, a in permission_keys() if effective[m][a]}
