"""业务域词表单测 —— 归一化、别名、多数票的口径必须与库里数据一致。"""

import pytest

from app.services.knowledge.business_domains import (
    BUSINESS_DOMAINS,
    DOMAIN_DESCRIPTIONS,
    domain_suggestions,
    domain_vocabulary,
    is_known_domain,
    majority_domain,
    normalize_domain,
)


def test_every_domain_has_description():
    """每个域都必须有一句话说明，否则出题人分不清「协议」和「苏标」。"""
    missing = [d for d in BUSINESS_DOMAINS if not DOMAIN_DESCRIPTIONS.get(d)]
    assert not missing, f"缺说明的域：{missing}"


def test_no_duplicate_domains():
    assert len(BUSINESS_DOMAINS) == len(set(BUSINESS_DOMAINS))


@pytest.mark.parametrize("raw,expected", [
    ("线路", "线路"),
    (" 线路 ", "线路"),
    ("苏标协议", "苏标"),
    ("苏标扩展", "协议"),
    ("JT808", "协议"),
    ("jt1078", "协议"),
    ("TMP平台", "TMP"),
    ("tmp", "TMP"),
    ("录像上传", "录像"),
    ("ADS", None),          # 认不出来返回 None，不猜
    ("", None),
    (None, None),
])
def test_normalize_domain(raw, expected):
    assert normalize_domain(raw) == expected


def test_normalize_domain_handles_domain_plus_suffix():
    """「超速规则」「客流逻辑」这类「域 + 后缀」的标题要能归到域。"""
    assert normalize_domain("超速规则") == "超速"
    assert normalize_domain("客流逻辑") == "客流"


def test_normalize_domain_prefers_longest_match():
    """同时包含「苏标」和「协议」时取更具体的那个，避免被短词抢走。"""
    assert normalize_domain("苏标协议") == "苏标"


def test_is_known_domain():
    assert is_known_domain("线路")
    assert is_known_domain("JT808")
    assert not is_known_domain("不存在的域")


def test_domain_suggestions_offers_closest():
    """词表外写法要能给出近似词，供界面一键替换。"""
    assert "苏标" in domain_suggestions("苏标协议")
    assert "线路" in domain_suggestions("线路相关")
    assert domain_suggestions("完全无关的东西") == []


def test_majority_domain_picks_clear_winner():
    assert majority_domain(["协议", "协议", "录像", "录像", "协议"]) == "协议"


def test_majority_domain_returns_none_on_tie():
    """平票不裁决 —— 交给标题或人，避免二选一随机。"""
    assert majority_domain(["协议", "录像"]) is None


def test_majority_domain_requires_majority():
    """未过半（三种各一）也不裁决。"""
    assert majority_domain(["协议", "录像", "苏标"]) is None


def test_majority_domain_ignores_unknown_values():
    assert majority_domain(["协议", "胡乱写的", None, ""]) == "协议"


def test_majority_domain_empty():
    assert majority_domain([]) is None
    assert majority_domain([None, ""]) is None


def test_domain_vocabulary_shape():
    vocab = domain_vocabulary()
    assert vocab["domains"] == list(BUSINESS_DOMAINS)
    assert vocab["descriptions"]["线路"]
    assert vocab["aliases"]["jt808"] == "协议"
