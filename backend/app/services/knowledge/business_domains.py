"""业务域词表 —— 知识文档与黄金集样本共用的受控分类词。

为什么需要这一层：`knowledge_documents.category` 与 `golden_samples.category` 是
同一列名、不同用法。生产库里前者全空（active 16 条：14 条 NULL、2 条空串），
后者用的是人约定的业务域（线路 / TMP / 协议 …）。没有受控词表时，两边都在自由
填字，于是同一件事出现「苏标」「苏标协议」「JT1078」三种写法，既无法按域筛选，
也无法据域统计覆盖率。

口径（刻意的取舍）：
  - 词表**只收录库中真实出现过的域**，不预先发明「报站」「调度」这类没有数据的
    分类 —— 空分类会让人以为系统丢了东西；
  - 一个知识文档可以横跨多个域（JT1078 文档里既有协议条目也有录像条目），所以
    「文档的域」是**主域**：由文档标题或该文档已有样本的多数票决定，不是硬绑定；
  - 允许前端用 allow-create 输入词表外的值，但校验会给出 warning —— 挡死会让人
    绕过去直接改库，那才是最坏的结果。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# 受控业务域：与生产库 golden_samples.category 的 15 个取值一一对应。
BUSINESS_DOMAINS = (
    "线路",
    "超速",
    "客流",
    "录像",
    "算法",
    "协议",
    "平台对接",
    "设备端",
    "日志搜索",
    "通讯",
    "苏标",
    "GB28787",
    "TMP",
    "现场问题",
    "负样本",
)

# 展示用说明：出题人靠它判断某题该归哪个域（比只给词名有用）。
DOMAIN_DESCRIPTIONS: Dict[str, str] = {
    "线路": "线路文件、报站与切站、定点进出、换向点、分段限速",
    "超速": "超速判定规则、超速报警与预警的起止",
    "客流": "客流统计的上报时机与清空逻辑",
    "录像": "录像封装、上传、完整性，录像相关指令",
    "算法": "ADAS/DSM 等算法的报警与型号支持",
    "协议": "JT808 / JT1078 / 苏标等协议指令与注册流程",
    "平台对接": "与第三方平台（启迪云控等）的连接与对接排障",
    "设备端": "设备本体行为：开机、登录、密钥、下载",
    "日志搜索": "在日志里检索关键字、版本号、协议启动类型",
    "通讯": "4G/信号值、拨号、网络连通性",
    "苏标": "苏标扩展协议：告警上传、附件、语音",
    "GB28787": "GB28787 标准相关：刷卡签到等",
    "TMP": "TMP 平台：登录、下载文件、XML 更新、车辆编号",
    "现场问题": "具体现场的个案问题（某城市某设备的实际故障）",
    "负样本": "知识库无法回答的问题：闲聊、超范围、信息不足，应拒答或追问",
}

# 别名 → 规范域。键一律做「去空白 + 大写英文」归一化后比较。
DOMAIN_ALIASES: Dict[str, str] = {
    "jt808": "协议",
    "jt1078": "协议",
    "jt/t808": "协议",
    "jt/t1078": "协议",
    "苏标协议": "苏标",
    "苏标扩展": "协议",
    "gb28787签到": "GB28787",
    "gb-28787": "GB28787",
    "tmp平台": "TMP",
    "录像上传": "录像",
    "视频": "录像",
    "算法报警": "算法",
    "adas": "算法",
    "dsm": "算法",
    "网络": "通讯",
    "4g": "通讯",
    "信号": "通讯",
    "日志": "日志搜索",
    "检索": "日志搜索",
    "现场": "现场问题",
    "个案": "现场问题",
    "负向": "负样本",
    "拒答": "负样本",
}


def _canonical_key(value: str) -> str:
    return (value or "").strip().replace(" ", "").upper()


# 别名表按可读的小写形式维护，查表时用归一化键 —— 这样 "JT808" / "jt808" /
# " jt808 " 都能命中同一项，不必在表里重复写多种大小写。
_ALIAS_LOOKUP: Dict[str, str] = {
    _canonical_key(alias): domain for alias, domain in DOMAIN_ALIASES.items()
}

# 规范域自身也建一张归一化索引：库里出现过小写 "tmp"，不该因为大小写不同
# 就被判成「词表外的值」而漏掉。
_DOMAIN_LOOKUP: Dict[str, str] = {
    _canonical_key(domain): domain for domain in BUSINESS_DOMAINS
}


def normalize_domain(value: Optional[str]) -> Optional[str]:
    """把任意写法归一化成规范域；认不出来返回 None（不猜）。

    顺序：精确命中词表 → 归一化后命中词表（大小写差异）→ 别名表 →
    词表项被包含在值里（「超速规则」→ 超速）。
    """
    text = (value or "").strip()
    if not text:
        return None
    if text in BUSINESS_DOMAINS:
        return text

    key = _canonical_key(text)
    if key in _DOMAIN_LOOKUP:
        return _DOMAIN_LOOKUP[key]

    alias = _ALIAS_LOOKUP.get(key)
    if alias:
        return alias

    # 「超速规则」「客流逻辑」这类「域 + 后缀」的标题
    candidates = [domain for domain in BUSINESS_DOMAINS if domain in text]
    if candidates:
        # 取最长（最具体）的那个：避免「苏标」被「标」类短词抢走
        return max(candidates, key=len)
    return None


def is_known_domain(value: Optional[str]) -> bool:
    return normalize_domain(value) is not None


def domain_suggestions(value: str, limit: int = 3) -> List[str]:
    """词表外写法 → 最接近的规范域，供界面一键替换。

    先试别名/归一化（「苏标协议」直接给「苏标」），再退回子串匹配。
    """
    text = (value or "").strip()
    if not text:
        return []
    normalized = normalize_domain(text)
    if normalized and normalized != text:
        return [normalized]

    key = _canonical_key(text)
    scored = []
    for domain in BUSINESS_DOMAINS:
        dkey = _canonical_key(domain)
        if dkey in key or key in dkey:
            scored.append((len(dkey), domain))
    scored.sort(reverse=True)
    return [domain for _, domain in scored[:limit]]


def domain_vocabulary() -> Dict[str, Any]:
    """词表本体（键、说明、别名），前端下拉与文档共用一份。"""
    return {
        "domains": list(BUSINESS_DOMAINS),
        "descriptions": dict(DOMAIN_DESCRIPTIONS),
        "aliases": dict(DOMAIN_ALIASES),
    }


def majority_domain(values: List[Optional[str]]) -> Optional[str]:
    """一组归类里的多数域；不足半数或出现平票时返回 None。

    为什么不是「取第一个」：同一个知识文档横跨多个域是常态（JT1078 文档里既有
    协议条目也有录像条目），取第一个等于按样本录入顺序随机决定，换个录入顺序
    预填结果就变了。平票同样不做裁决 —— 交给标题或人。
    """
    counts: Dict[str, int] = {}
    total = 0
    for value in values:
        domain = normalize_domain(value)
        if domain is None:
            continue
        counts[domain] = counts.get(domain, 0) + 1
        total += 1
    if not counts or total == 0:
        return None
    ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)
    top_domain, top_count = ranked[0]
    if len(ranked) > 1 and ranked[1][1] == top_count:
        return None  # 平票
    if top_count * 2 < total:
        return None  # 未过半
    return top_domain
