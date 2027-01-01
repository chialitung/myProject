import io
from datetime import date

from docx import Document
from docx.enum.text import WD_COLOR_INDEX

from app.modules.meetings import minutes_v2 as m


def make_item():
    return {
        "id": "a" * 32,
        "title": "污水处理厂竣工验收协调会",
        "created": 1754889600000,  # 2025-08-12 08:00:00 Beijing (Tue)
        "time_is_import": False,
        "finished": True,
        "people": {"1": {"name": "陈晓东"}, "2": {"name": "周建军"}},
        "turns": [
            {"start": 0, "end": 32000, "speaker": 1, "text": "地点在临潼区污水处理厂三楼会议室。", "final": True},
            {"start": 32000, "end": 64000, "speaker": 2, "text": "9月5日前陈晓东将结算资料报区财政局。", "final": True},
        ],
        "marks": [],
    }


def test_preselect_scenarios_and_import_time():
    for title, expected in (
        ("三季度股东会", "shareholder"),
        ("第 14 次监理例会", "supervision"),
        ("竣工验收协调会", "acceptance"),
        ("年度考核汇报会", "assessment"),
        ("普通项目例会", "general"),
    ):
        item = make_item()
        item["title"] = title
        assert m.preselect(item)["scenario"] == expected
    item = make_item()
    item["title"] = "沟通复盘专场"
    assert m.preselect(item)["template"] == m.TEMPLATE_BEHAVIOR
    item["title"] = "字段核对会"
    # ordinary title defaults to official template
    assert m.preselect(item)["template"] == m.TEMPLATE_OFFICIAL

    item = make_item()
    item["time_is_import"] = True
    p = m.preselect(item)
    assert p["defaults"]["time"] == ""
    assert "导入时间" in p["defaults"]["import_time_note"]


def test_resolve_deadline_rules():
    base = date(2025, 8, 12)  # Tuesday
    assert m.resolve_deadline("2025年9月5日前", base)[0] == "2025-09-05"
    assert m.resolve_deadline("9月底前", base)[0] == "2025-09-30"
    assert m.resolve_deadline("本月底前", base)[0] == "2025-08-31"
    assert m.resolve_deadline("本周内", base)[0] == "2025-08-15"
    # Sunday meeting -> Friday of following week
    assert m.resolve_deadline("本周内", date(2025, 8, 10))[0] == "2025-08-15"
    assert m.resolve_deadline("下周一前", base)[0] == "2025-08-18"
    assert m.resolve_deadline("年底前", base)[0] == "2025-12-31"
    assert m.resolve_deadline("3个工作日内", base)[0] == "2025-08-15"
    assert m.resolve_deadline("5日内", base)[0] == "2025-08-17"
    assert m.resolve_deadline("回头再说", base) == (m.PENDING["deadline"], "原话期限：回头再说")
    assert m.resolve_deadline("1月5日前", date(2025, 12, 20))[0] == "2026-01-05"


def test_build_content_anti_hallucination_and_card_contract():
    item = make_item()
    cand = {
        "place": "临潼区污水处理厂三楼会议室",
        "host": "",
        "attendees": ["说话人1", "周建军"],
        "topics": [{"title": "结算资料报送", "content": ["讨论了结算资料报送安排"], "refs": [2]}],
        "resolutions": [{"text": "会议决定按原定节点组织验收", "refs": [1]}],
        "todos": [
            {"desc": "将完整结算资料报送区财政局", "responsible": "说话人1", "deadline_raw": "9月5日前", "refs": [2]},
            {"desc": "整理会议纪要", "responsible": "相关部门", "deadline_raw": "9月5日前", "refs": [2]},
            # Model invented a deadline phrase not present in cited utterances.
            {"desc": "核对现场设备", "responsible": "说话人2", "deadline_raw": "10月1日前", "refs": [1]},
        ],
    }
    overrides = {"footer": {"recorder": "", "org": "项目公司", "date": "2025年8月12日"}}
    content, footer = m.build_gov_content(cand, item, overrides)
    assert content["host"] == m.PENDING["host"]
    assert "陈晓东" in content["attendees"]
    assert content["todos"][0]["responsible"] == "陈晓东"
    assert content["todos"][0]["deadline"] == "2025-09-05"
    assert content["todos"][1]["responsible"] == m.PENDING["responsible"]
    assert content["todos"][1]["deadline"] == "2025-09-05"
    assert content["todos"][2]["deadline"] == m.PENDING["deadline"]
    assert "原话期限" not in content["todos"][2]["remark"]

    card = m.to_skill_card(content)
    assert set(card.keys()) == {
        "topic", "time", "place", "host", "attendees", "topics", "resolutions", "todos",
    }
    assert isinstance(card["resolutions"][0], str)
    assert set(card["topics"][0].keys()) == {"title", "content"}
    assert set(card["todos"][0].keys()) == {"desc", "responsible", "deadline", "remark"}

    quality = m.quality_report(content, "general", footer)
    assert quality["verdict"] == "REVIEW"
    assert quality["placeholder_count"] >= 1


def test_official_docx_layout_and_yellow_pending_marks():
    item = make_item()
    content, footer = m.build_gov_content({
        "place": "", "host": "", "attendees": ["陈晓东"],
        "topics": [{"title": "验收准备", "content": ["现场整改已基本完成"], "refs": [1]}],
        "resolutions": [{"text": "同意按程序组织验收", "refs": [1]}],
        "todos": [{"desc": "报送结算资料", "responsible": "", "deadline_raw": "", "refs": [2]}],
    }, item, {"footer": {"recorder": "记录人甲", "org": "项目公司", "date": "2025年8月12日"}})
    draft = {"template": "official", "scenario": "general", "content": content, "footer": footer}
    raw = m.official_docx(draft)
    doc = Document(io.BytesIO(raw))
    sec = doc.sections[0]
    assert round(sec.top_margin.cm, 1) == 3.7
    assert round(sec.bottom_margin.cm, 1) == 3.5
    assert round(sec.left_margin.cm, 1) == 2.8
    assert round(sec.right_margin.cm, 1) == 2.6
    texts = [p.text for p in doc.paragraphs]
    assert texts[0].endswith("会议纪要")
    assert "一、会议议题" in texts and "二、会议决议" in texts and "三、待办事项" in texts
    assert "陈晓东" in " ".join(texts)
    assert doc.tables and len(doc.tables[0].columns) == 5
    assert [c.text for c in doc.tables[0].rows[0].cells] == ["序号", "事项", "责任人", "期限", "备注"]
    # Yellow highlight on 【待核】 placeholders.
    highlighted = []
    for p in list(doc.paragraphs) + [p for row in doc.tables[0].rows for cell in row.cells for p in cell.paragraphs]:
        for run in p.runs:
            if run.font.highlight_color == WD_COLOR_INDEX.YELLOW:
                highlighted.append(run.text)
    assert any("【待核" in h for h in highlighted)
    # Footer contains PAGE field.
    footer_xml = sec.footer._element.xml
    assert "PAGE" in footer_xml

    md = m.official_markdown(draft)
    assert "## 一、会议议题" in md and "| 序号 | 事项 | 责任人 | 期限 | 备注 |" in md and "（内部资料" not in md
    csv_bytes = m.todo_csv(draft)
    assert csv_bytes.startswith(b"\xef\xbb\xbf")


def test_sanitize_user_content_preserves_manual_edits_and_marks_placeholders():
    content = m.sanitize_user_content({
        "topic": "我改过的主题", "time": "2025年8月13日 09:00", "place": "二楼会议室", "host": "陈晓东",
        "attendees": "陈晓东、周建军",
        "topics": [{"title": "议题A", "content": "第一行\n第二行", "refs": [1, 99, -3]}],
        "resolutions": [{"text": "会议决定 1．测试", "refs": [2]}],
        "todos": [{"desc": "手动改的事项", "responsible": "", "deadline": "下周三", "remark": "手动备注", "refs": []}],
    }, 10)
    assert content["topic"] == "我改过的主题"
    assert content["attendees"] == ["陈晓东", "周建军"]
    assert content["topics"][0]["content"] == ["第一行", "第二行"]
    assert content["topics"][0]["refs"] == [1]
    assert content["todos"][0]["deadline"] == "下周三"  # user edit not overwritten
    assert content["todos"][0]["responsible"] == m.PENDING["responsible"]
    q = m.quality_report(content)
    assert q["verdict"] == "REVIEW" and q["todo_count"] == 1



def test_turn_hints_and_offtopic_protection():
    turns = [
        {"start": 0, "end": 32000, "speaker": 1, "text": "喂，你听得到吗？麦克风还没调好"},
        {"start": 32000, "end": 64000, "speaker": 2, "text": "周末大家去哪玩了？"},
        {"start": 64000, "end": 96000, "speaker": 1, "text": "好，现在开始开会，第一项议题是结算"},
        {"start": 96000, "end": 128000, "speaker": 1, "text": "我负责在9月5日前把结算资料报区财政局"},
        {"start": 128000, "end": 160000, "speaker": 1, "text": "今天就到这里，散会"},
        {"start": 160000, "end": 192000, "speaker": 2, "text": "晚上一起去吃烧烤吧"},
        {"start": 192000, "end": 224000, "speaker": 1, "text": "等等，刚才那条改到9月8日前交，我负责"},
    ]
    item = dict(turns=turns)
    hints = m.turn_hint_map(item)
    assert hints[1] == "pre_meeting" and hints[2] == "pre_meeting"
    assert hints[3] == "normal" and hints[4] == "normal" and hints[5] == "normal"
    assert hints[6] == "post_close" and hints[7] == "post_close"

    # Protection keeps post-close deadline correction and deadline-bearing ids out of final exclusion.
    final, rescued = m.filter_offtopic_ids([1, 2, 6, 7], turns, set(range(1, 8)))
    assert final == [1, 2, 6] and 7 not in final and rescued == 1

    # validate_gov excludes offtopic-only refs: pure chatter item dropped, valid item kept.
    data = {
        "place": "", "host": "", "attendees": [], "off_topic_ids": final,
        "topics": [
            {"title": "闲聊话题不应保留", "content": "讨论了烧烤", "refs": [6]},
            {"title": "结算报送安排", "content": "9月5日前报送", "refs": [1, 4]},
        ],
        "resolutions": [], "todos": [],
    }
    out, bad = m.validate_gov(data, set(range(1, 8)), exclude_ref_ids=set(final))
    assert len(out["topics"]) == 1 and out["topics"][0]["title"] == "结算报送安排"
    assert out["topics"][0]["refs"] == [4] and bad == 1



def test_long_opening_statement_protected_from_offtopic():
    long_opening = (
        "我们就开始本次的一个述标啊，首先很荣幸啊能代表德勤来参加咱们这次招标工作。"
        "我们其实更想把这次述标作为明年27年的一个对相关项目的建议和一个回顾。"
        "我们的建议还是延续现有项目的主体顾问资源，另一方面结合现在新增的编制和人力成本需求，"
        "增加了一名顾问罗晓东去承接新增需求，确保资源跟现在的范围有对应，现场5位同事就是未来项目的核心资源。"
    )
    assert len(long_opening) >= 120
    assert m.is_protected_offtopic(long_opening) is True
    final, rescued = m.filter_offtopic_ids([1, 2], [{ "text": "听得到吗" }, {"text": long_opening}], {1, 2})
    assert final == [1] and rescued == 1



def test_off_topic_schema_last_and_cited_ref_never_excluded():
    assert list(m.SCHEMA_GOV["properties"].keys())[-1] == "off_topic_ids"
    assert "off_topic_ids" in m.SCHEMA_GOV["required"]



def test_local_pre_offtopic_filter_and_source_rows():
    turns = [
        {"start": 0, "text": "喂听得到吗，调一下麦克风线"},
        {"start": 200000, "text": "下午堵不堵车，周末去哪玩"},
        {"start": 400000, "text": "我负责9月5日前提交预算方案"},
        {"start": 700000, "text": "那这样我们先开始吧"},
        {"start": 720000, "text": "本次述标介绍德勤团队与项目方案，团队包括项目总监和业务架构师，延续现有顾问资源并结合编制人力成本需求。" * 3},
    ]
    item = {"turns": turns}
    local = m.local_pre_offtopic_ids(item)
    assert local == {1, 2}
    ids = [r["id"] for g in m.source_rows(item, 6000, exclude_ids=local) for r in g]
    assert 1 not in ids and 2 not in ids and 3 in ids and 4 in ids and 5 in ids
