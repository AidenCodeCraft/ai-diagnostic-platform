"""model_pricing 的单元测试：目录命中、别名、时段、降级、费用计算。"""

import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))))

from app.services.system import model_pricing  # noqa: E402

BEIJING_TZ = model_pricing.BEIJING_TZ


@pytest.fixture(autouse=True)
def _reset_pricing_cache():
    """每个用例前清缓存，避免上一次解析结果串味。"""
    model_pricing.reset_cache()
    yield
    model_pricing.reset_cache()


def test_catalog_hit_by_canonical_model():
    resolved = model_pricing.resolve_price("deepseek", "deepseek-v4-flash")
    assert resolved["model_key"] == "deepseek-v4-flash"
    assert resolved["source"] == model_pricing.SOURCE_CATALOG
    assert resolved["input_per_million"] == 2.0
    assert resolved["output_per_million"] == 8.0
    assert resolved["cached_input_per_million"] == 0.04


def test_catalog_hit_by_alias():
    """deepseek-flash 是 deepseek-v4-flash 的别名（官方页面上的写法）。"""
    resolved = model_pricing.resolve_price("deepseek", "deepseek-flash")
    assert resolved["model_key"] == "deepseek-v4-flash"
    assert resolved["source"] == model_pricing.SOURCE_CATALOG


def test_catalog_hit_by_provider_only():
    """只给 provider、给不出模型时，用该供应商的代表档位（source=provider）。"""
    resolved = model_pricing.resolve_price("DeepSeek", None)
    assert resolved["source"] == model_pricing.SOURCE_PROVIDER
    assert resolved["model_key"] == "deepseek-v4-flash"


def test_catalog_miss_falls_back_to_default_price():
    """供应商不在目录里（openai）→ 用内置默认单价，来源标记 default。"""
    resolved = model_pricing.resolve_price("openai", "gpt-4o")
    assert resolved["model_key"] is None
    assert resolved["source"] == model_pricing.SOURCE_DEFAULT
    assert resolved["input_per_million"] == model_pricing.DEFAULT_INPUT_PRICE
    assert resolved["output_per_million"] == model_pricing.DEFAULT_OUTPUT_PRICE


def test_model_miss_uses_provider_representative():
    """模型标识不认识、但供应商在目录里 → 用该供应商代表档位（source=provider）。"""
    resolved = model_pricing.resolve_price("deepseek", "deepseek-unknown-model")
    assert resolved["model_key"] == "deepseek-v4-flash"
    assert resolved["source"] == model_pricing.SOURCE_PROVIDER
    assert resolved["input_per_million"] == 2.0


def test_manual_price_settings_are_gone():
    """手工单价已移除：resolve_price 不再读系统参数，结果只由目录决定。"""
    from app.services.system import system_config

    config = system_config.get_system_config()
    assert "token_price_input_per_million" not in config
    assert "token_price_output_per_million" not in config
    assert "token_price_mode" not in config
    # 旧配置里的残留键会被 normalize 丢弃，不会影响解析结果
    normalized = system_config.normalize(
        {"token_price_input_per_million": 99, "tokenPriceMode": "manual"}
    )
    assert "token_price_input_per_million" not in normalized
    assert "token_price_mode" not in normalized
    resolved = model_pricing.resolve_price("deepseek", "deepseek-v4-flash")
    assert resolved["input_per_million"] == 2.0


def test_is_off_peak_boundaries():
    """时段按北京时间判定，与服务器本地时区无关。

    官方口径：周一至周五 09:00-12:00、14:00-18:00 为高峰，其余为空闲。
    2026-12-02 是周三（工作日），2026-12-05 是周六。
    """

    def beijing(day, hour, minute):
        return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING_TZ)

    # 工作日高峰窗口（左闭右开）
    assert model_pricing.is_off_peak(beijing(2, 9, 0)) is False
    assert model_pricing.is_off_peak(beijing(2, 11, 59)) is False
    assert model_pricing.is_off_peak(beijing(2, 14, 0)) is False
    assert model_pricing.is_off_peak(beijing(2, 17, 59)) is False
    # 工作日高峰之外（早间、午休、晚间、深夜）全部空闲
    assert model_pricing.is_off_peak(beijing(2, 8, 59)) is True
    assert model_pricing.is_off_peak(beijing(2, 12, 0)) is True
    assert model_pricing.is_off_peak(beijing(2, 13, 59)) is True
    assert model_pricing.is_off_peak(beijing(2, 18, 0)) is True
    assert model_pricing.is_off_peak(beijing(2, 23, 0)) is True
    assert model_pricing.is_off_peak(beijing(2, 3, 0)) is True
    # 周末全天空闲（即使落在工作日的高峰时刻）
    assert model_pricing.is_off_peak(beijing(5, 10, 0)) is True
    assert model_pricing.is_off_peak(beijing(6, 15, 0)) is True


def test_is_off_peak_independent_of_server_timezone():
    """同一 UTC 时刻，判定结果不随本地时区变化。"""
    # 2026-12-02T16:30Z = 北京时间 2026-12-03 00:30（周四深夜 → 空闲）
    assert model_pricing.is_off_peak(datetime(2026, 12, 2, 16, 30, tzinfo=timezone.utc)) is True
    # 2026-12-02T08:00Z = 北京时间 16:00（周三工作日下午高峰）
    assert model_pricing.is_off_peak(datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)) is False
    # 2026-12-05T02:00Z = 北京时间 2026-12-05 10:00（周六上午 → 空闲）
    assert model_pricing.is_off_peak(datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc)) is True


def test_cost_yuan_uses_off_peak_and_cached_price():
    resolved = model_pricing.resolve_price("deepseek", "deepseek-v4-flash")
    peak_moment = datetime(2026, 12, 2, 15, 0, tzinfo=BEIJING_TZ)
    off_moment = datetime(2026, 12, 2, 3, 0, tzinfo=BEIJING_TZ)

    # 1M 输入 + 1M 输出，高峰：2 + 8 = 10 元
    assert model_pricing.cost_yuan(
        resolved, prompt_tokens=1_000_000, completion_tokens=1_000_000, moment=peak_moment
    ) == pytest.approx(10.0)

    # 同一份用量，空闲时段：1 + 4 = 5 元
    assert model_pricing.cost_yuan(
        resolved, prompt_tokens=1_000_000, completion_tokens=1_000_000, moment=off_moment
    ) == pytest.approx(5.0)


def test_cost_yuan_splits_cached_input():
    """缓存命中的输入走更低单价，命中部分不按未命中价计。"""
    resolved = model_pricing.resolve_price("deepseek", "deepseek-v4-flash")
    peak = datetime(2026, 12, 2, 15, 0, tzinfo=BEIJING_TZ)
    # 1M 输入，全部缓存命中：0.04 元（而不是 2 元）
    assert model_pricing.cost_yuan(
        resolved, prompt_tokens=1_000_000, completion_tokens=0, cached_tokens=1_000_000, moment=peak
    ) == pytest.approx(0.04)
    # 一半命中：0.5M * 2 + 0.5M * 0.04 = 1.02
    assert model_pricing.cost_yuan(
        resolved, prompt_tokens=1_000_000, completion_tokens=0, cached_tokens=500_000, moment=peak
    ) == pytest.approx(1.02)


def test_cost_yuan_clamps_cached_to_prompt():
    """cached 超过 prompt 时不产生负数费用。"""
    resolved = model_pricing.resolve_price("deepseek", "deepseek-v4-flash")
    peak = datetime(2026, 12, 2, 15, 0, tzinfo=BEIJING_TZ)
    cost = model_pricing.cost_yuan(
        resolved, prompt_tokens=100, completion_tokens=0, cached_tokens=999, moment=peak
    )
    assert cost >= 0
    assert cost == pytest.approx(100 / 1_000_000 * 0.04)


def test_catalog_snapshot_has_both_deepseek_models():
    snapshot = model_pricing.catalog_snapshot()
    keys = {item["model_key"] for item in snapshot}
    assert "deepseek-v4-flash" in keys
    assert "deepseek-v4-pro" in keys
    flash = next(item for item in snapshot if item["model_key"] == "deepseek-v4-flash")
    assert flash["input_per_million"] == 2.0
    assert flash["off_peak_input_per_million"] == 1.0
    assert "deepseek-flash" in flash["aliases"]


def test_v4_pro_prices_match_official_table():
    resolved = model_pricing.resolve_price("deepseek", "deepseek-v4-pro")
    assert resolved["input_per_million"] == 9.0
    assert resolved["cached_input_per_million"] == 0.30
    assert resolved["output_per_million"] == 27.0
    assert resolved["off_peak_input_per_million"] == 4.5
    assert resolved["off_peak_output_per_million"] == 13.5
