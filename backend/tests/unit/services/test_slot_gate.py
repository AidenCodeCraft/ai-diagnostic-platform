"""槽位闸门测试（P1 步骤 1）。"""

from datetime import datetime

import pytest

from app.services.chat.slot_gate import (
    build_slot_clarification,
    extract_city,
    extract_device,
    extract_phenomenon,
    extract_slots,
    merge_slots,
    parse_beijing_time,
)

NOW = datetime(2026, 8, 3, 10, 0)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("设备在 2026-08-02 14:22 黑屏", datetime(2026, 8, 2, 14, 22)),
        ("2026/08/02 14:22:31 的时候断网", datetime(2026, 8, 2, 14, 22)),
        ("8月2日14:22 起不上报", datetime(2026, 8, 2, 14, 22)),
        ("8月2日下午3点20 出问题", datetime(2026, 8, 2, 15, 20)),
    ],
)
def test_parse_absolute_time(text, expected):
    assert parse_beijing_time(text, now=NOW) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("昨天下午3点开始黑屏", datetime(2026, 8, 2, 15, 0)),
        ("今天 09:15 断网", datetime(2026, 8, 3, 9, 15)),
        ("前日凌晨1点20离线", datetime(2026, 8, 1, 1, 20)),
    ],
)
def test_parse_relative_time(text, expected):
    assert parse_beijing_time(text, now=NOW) == expected


def test_parse_time_returns_none_without_time():
    assert parse_beijing_time("设备黑屏了", now=NOW) is None
    assert parse_beijing_time("", now=NOW) is None


def test_extract_city_from_whitelist_and_suffix():
    assert extract_city("深圳的 L10 黑屏") == "深圳"
    assert extract_city("在长沙市某仓库") == "长沙"
    assert extract_city("现场设备异常") is None


def test_extract_device_prefers_hint_and_ignores_years():
    assert extract_device("L10 黑屏") == "L10"
    assert extract_device("型号：NL668 不上报") == "NL668"
    assert extract_device("2026 年 8 月 2 日黑屏") is None


def test_extract_phenomenon():
    assert extract_phenomenon("设备反复重启") in ("重启", "反复重启")
    assert extract_phenomenon("一切正常") is None


@pytest.mark.parametrize(
    "text",
    [
        "车辆偏离线路了怎么排查",   # 含「离线」子串但是路径问题
        "车辆偏离航线后报警",
        "信号强度突然变差",
        "报警灯一直闪",
    ],
)
def test_extract_phenomenon_ignores_compound_false_positives(text):
    """「偏离线路」这类复合词里的子串不能被当成故障现象。

    真实缺陷：全库 53 条题面回填时，「车辆偏离线路了怎么排查」被抽成
    phenomenon=离线 —— 偏离线路是路径问题，离线是通信问题，两个故障域
    完全不同，脏数据会把后续追问与检索一起带偏。
    """
    assert extract_phenomenon(text) != "离线"


def test_extract_phenomenon_still_finds_real_cases_next_to_compounds():
    """挖掉复合词不能连累同句里的真实现象。"""
    assert extract_phenomenon("车辆偏离线路然后设备黑屏了") == "黑屏"


@pytest.mark.parametrize(
    "text",
    [
        "进入具体限速区域后限速没有变化",   # 「区」是量词，不是行政区
        "需要区分两个版本",
        "某区段内限速异常",
    ],
)
def test_extract_city_rejects_measure_word_suffixes(text):
    """「区域 / 区分 / 区段」里的「区」不是地名后缀。

    真实缺陷：兜底正则 `(2~4 字)(市|区|县)` 把「进入具体限速区域」抽成
    城市「具体限速」。
    """
    assert extract_city(text) is None


def test_extract_city_keeps_real_suffix_forms():
    assert extract_city("车辆在佛山市顺德区抛锚") == "佛山"
    assert extract_city("临武县的设备离线") == "临武"


def test_extract_slots_complete():
    result = extract_slots(
        "深圳 L10 设备 2026-08-02 14:22 开始黑屏",
        has_attachment=True,
        now=NOW,
    )
    assert result.complete is True
    assert result.slots["city"] == "深圳"
    assert result.slots["device"] == "L10"
    assert result.slots["time"] == "2026-08-02 14:22"
    assert result.slots["attachment"] is True


def test_extract_slots_missing_order_is_stable():
    result = extract_slots("设备黑屏了", has_attachment=False, now=NOW)
    assert result.missing == ["city", "device", "time", "attachment"]
    assert result.complete is False


def test_clarification_asks_all_missing_at_once():
    text = build_slot_clarification(["city", "time", "attachment"])
    assert "城市" in text and "时间点（北京时间）" in text and "日志附件" in text
    assert "北京时间" in text  # 明确时区口径
    # 不是连环追问：三条缺失在同一段里
    assert text.count("还需要你补充") == 1


def test_merge_slots_keeps_existing_when_new_is_empty():
    merged = merge_slots({"city": "深圳", "device": "L10"}, {"city": None, "time": "2026-08-02 14:22"})
    assert merged == {"city": "深圳", "device": "L10", "time": "2026-08-02 14:22"}
