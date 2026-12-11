"""检索歧义：多个章节得分接近时生成澄清选项。"""

from app.services.chat.retrieval_ambiguity import find_ambiguous_candidates

QUERY = "进出站日志中搜索什么"


def _candidate(doc_id, title, section, score, status="active"):
    return {
        "doc_id": doc_id, "title": title, "section": section,
        "score": score, "status": status,
    }


class TestRetrievalAmbiguity:
    def test_close_scores_trigger_clarification(self):
        candidates = [
            _candidate(1, "线路", "5. 查看设备是否有进出站", 1.0),
            _candidate(2, "平台对接", "2. 查看平台连接信息", 0.95),
        ]
        result = find_ambiguous_candidates(candidates, QUERY)
        assert len(result) == 2
        assert "线路" in result[0].option_label()

    def test_clear_winner_no_clarification(self):
        candidates = [
            _candidate(1, "线路", "5. 查看设备是否有进出站", 1.0),
            _candidate(2, "平台对接", "2. 查看平台连接信息", 0.4),
        ]
        assert find_ambiguous_candidates(candidates, QUERY) == []

    def test_same_document_is_not_ambiguous(self):
        candidates = [
            _candidate(1, "FAQ", "5. 查看设备是否有进出站", 1.0),
            _candidate(1, "FAQ", "6. 手动触发报站", 0.98),
        ]
        assert find_ambiguous_candidates(candidates, QUERY) == []

    def test_user_already_named_section(self):
        candidates = [
            _candidate(1, "线路", "5. 查看设备是否有进出站", 1.0),
            _candidate(2, "平台对接", "2. 查看平台连接信息", 0.95),
        ]
        query = "线路 · 5. 查看设备是否有进出站"
        assert find_ambiguous_candidates(candidates, query) == []

    def test_draft_label(self):
        candidates = [
            _candidate(1, "FAQ", "5. 查看设备是否有进出站", 1.0, status="draft"),
            _candidate(2, "线路", "关键字", 0.96),
        ]
        labels = [c.option_label() for c in find_ambiguous_candidates(candidates, QUERY)]
        assert labels[0].endswith("（草稿）")

    def test_weak_matches_ignored(self):
        candidates = [
            _candidate(1, "A", "x", 0.1),
            _candidate(2, "B", "y", 0.09),
        ]
        assert find_ambiguous_candidates(candidates, QUERY) == []

    def test_heading_fragment_named_by_query(self):
        """用户问「超速逻辑」时，标题含「超速/限速逻辑」即算点名，不应再反问。

        「超速规则 · Mango 超速/限速逻辑说明 > 4. 备注」整串不在问题里，
        旧判据（整串子串比对）够不着，会误把三家文档一起反问。
        """
        candidates = [
            _candidate(8, "超速规则", "Mango 超速/限速逻辑说明 > 4. 备注", 1.0),
            _candidate(36, "线路", "10. 速度超过限速但未报开始超速 > 关键字", 0.98),
            _candidate(33, "苏标", "1. 录像开始封装为MP4格式 > 关键字解释", 0.97),
        ]
        assert find_ambiguous_candidates(candidates, "超速逻辑是怎么样子的？") == []

    def test_unnamed_query_still_asks(self):
        """问题没有点名任何标题时，仍应反问（防止把澄清能力改死）。"""
        candidates = [
            _candidate(8, "苏标", "5. 若设备有告警语音，平台无告警附件 > 现象", 1.0),
            _candidate(36, "线路", "11. 已经报了超速报警，应该连续间隔时间报，但是没有报 > 现象", 0.98),
        ]
        result = find_ambiguous_candidates(candidates, "报错了怎么办")
        assert len(result) == 2

    def test_second_candidate_named_is_enough(self):
        """用户点名的是次优候选时也不该反问。

        黄金集 #16 线上失败样本：问句里明确写了 TMP，但检索分最高的是一条
        「关键字」章节伪命中（标题与问句字面相近、内容无关），旧逻辑只检查 top，
        于是把用户已经给出的信息又问了一遍。
        """
        candidates = [
            _candidate(32, "某文档", "关键字", 1.0),
            _candidate(30, "TMP收到0x20003更改车辆编号、线路号信息", "2. TMP收到", 1.0),
            _candidate(33, "苏标", "关键字", 0.75),
        ]
        query = "TMP 收到 0x20003 修改车辆编号和线路号怎么办"
        assert find_ambiguous_candidates(candidates, query) == []
