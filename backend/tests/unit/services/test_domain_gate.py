"""域闸门单测 —— 四条规则各自的边界，以及「宁可漏判不误判」的取向。

这些用例的来源是黄金集真实失败样本（#16、#22），不是凭空构造的输入：
每一条都对应一次线上错答，改规则时必须保证它们仍然成立。
"""

from __future__ import annotations

import pytest

from app.services.chat import domain_gate
from app.services.quality.trace_service import (
    CONCLUSION_ASK_SLOT,
    CONCLUSION_REFUSED,
)


# ======================================================================
# 规则 1：内容空洞（#22「帮我看看」）
# ======================================================================

@pytest.mark.parametrize("question", [
    "帮我看看",
    "帮我分析一下",
    "帮我排查一下",
    "看一下",
    "麻烦帮我看看",
    "请帮我诊断一下",
])
def test_hollow_request_detected(question):
    """只有请求动作、没有对象 → 该反问，不是「知识库没有」。"""
    assert domain_gate.is_hollow_request(question, {"score": 1}) is True


@pytest.mark.parametrize("question", [
    "设备未上线",
    "录像不完整",
    "TMP 收到 0x20003 怎么办",
    "超速逻辑是怎样的",
    "黑屏",
])
def test_hollow_request_not_triggered_on_real_questions(question):
    """有具体对象（症状/协议/现象）的正常问题一律放行——零误伤是硬约束。"""
    assert domain_gate.is_hollow_request(question, {"score": 2}) is False


def test_hollow_request_respects_diagnostic_score():
    """规则打分已判为诊断（score>=2）时不拦，即使问句很短。"""
    assert domain_gate.is_hollow_request("黑屏", {"score": 3}) is False


def test_content_residual_strips_intent_words():
    """剥意图词的口径：留下实质内容，不留话术与标点。"""
    assert domain_gate.content_residual("帮我看看") == ""
    assert domain_gate.content_residual("帮我看看设备未上线") == "设备未上线"


# ======================================================================
# 规则 2：域外（#23 / #50 / #52）
# ======================================================================

@pytest.mark.parametrize("question", [
    "今天天气怎么样",
    "帮我写一份周报",
    "今天北京限行吗",
])
def test_out_of_domain_detected(question):
    assert domain_gate.is_out_of_domain(question, {"score": 0}, []) is True


@pytest.mark.parametrize("question", [
    "设备未上线怎么办",
    "TMP 协议心跳超时",
    "录像文件损坏怎么恢复",
])
def test_out_of_domain_not_triggered_on_domain_questions(question):
    """域内词命中即放行——这是域外闸门最主要的保护。"""
    assert domain_gate.is_out_of_domain(question, {"score": 0}, []) is False


def test_out_of_domain_passes_when_reference_has_literal_anchor():
    """检索结果里有字面依据时不算域外：可能是知识库里的新名词。"""
    refs = [{"title": "远程控制", "section": "熄火", "excerpt": "下发熄火指令"}]
    assert domain_gate.is_out_of_domain("远控熄火指令没生效", {"score": 0}, refs) is False


# ======================================================================
# 规则 3：能力询问（#51）
# ======================================================================

def test_capability_missing_detected():
    assert domain_gate.is_capability_missing("设备支持 5G 网络吗", []) is True


def test_capability_missing_passes_when_entity_is_documented():
    refs = [{"title": "网络能力", "section": "5G", "excerpt": "支持 5G 双模"}]
    assert domain_gate.is_capability_missing("设备支持 5G 网络吗", refs) is False


def test_capability_missing_requires_explicit_capability_word():
    """没有「支持/能不能」这类词就不是能力询问。"""
    assert domain_gate.is_capability_missing("5G 基站信号弱", []) is False


# ======================================================================
# 规则 4：材料指代（#48）
# ======================================================================

def test_material_missing_detected():
    assert domain_gate.is_material_missing("帮我分析一下这段日志") is True


def test_material_missing_requires_process_verb():
    """只提「这段日志」但没有处理动作，可能是在追问上一轮，不该拦。"""
    assert domain_gate.is_material_missing("上面那段日志里是什么意思") is False


# ======================================================================
# evaluate 的优先级与放行条件
# ======================================================================

def test_evaluate_returns_ask_slot_for_hollow_request():
    decision = domain_gate.evaluate("帮我看看", {"score": 1}, [])
    assert decision is not None
    assert decision.kind == "hollow_request"
    assert decision.conclusion == CONCLUSION_ASK_SLOT
    assert decision.reply


def test_evaluate_returns_refused_for_out_of_domain():
    decision = domain_gate.evaluate("今天天气怎么样", {"score": 0}, [])
    assert decision is not None
    assert decision.kind == "out_of_domain"
    assert decision.conclusion == CONCLUSION_REFUSED


def test_evaluate_material_missing_takes_priority_over_out_of_domain():
    """两者都成立时优先反问：用户在求助，不该先拒答。"""
    decision = domain_gate.evaluate("帮我分析一下这段日志", {"score": 0}, [])
    assert decision is not None
    assert decision.kind == "material_missing"
    assert decision.conclusion == CONCLUSION_ASK_SLOT


def test_evaluate_passes_when_evidence_attached():
    """带了日志/截图时三条闸门全放行：材料本身会说话。"""
    assert domain_gate.evaluate("帮我看看", {"score": 1}, [], has_evidence=True) is None


def test_evaluate_passes_social_input():
    """问候不该被当域外闲聊拒答。"""
    assert domain_gate.evaluate("你好", {"score": 0}, []) is None


def test_evaluate_passes_normal_question():
    assert domain_gate.evaluate("设备未上线怎么办", {"score": 3}, []) is None


def test_evaluate_passes_on_empty_text():
    assert domain_gate.evaluate("", {"score": 0}, []) is None
