import pytest

from app.modules.ai.pipeline import layered

DELAY = "在ABC的时候现在改来不及了，我们可以放在以后改，"
EARLY = "然后在DEF填写这个步骤里边，我们就先按照新的这种方式去先改掉了"
IF = "如果有两个替任岗位的，那那"
THEN = "那你就是两个人都得停了可以，对，你就出现在两个人的那个纪任清单里了"


@pytest.mark.parametrize(
    "body",
    [
        DELAY,
        EARLY,
        DELAY + "现在取消",
        DELAY + EARLY.replace("DEF", "ABC"),
        DELAY + EARLY.replace("先按", "不先按"),
        "如果" + DELAY + EARLY,
        IF,
        THEN,
        IF + "两个人都得停止工作",
        IF + THEN.replace("出现", "不出现"),
        IF + THEN.replace("你就", "主管就"),
        IF + THEN + "？",
    ],
)
def test_pair_needs_both_clauses_and_positive_direction(body):
    assert layered.paired_rule(body) is None


def replay(a, b, kind, title, gap="", state="current", layer="primary"):
    def fact(i, quote, start):
        return dict(
            id=i,
            role="action" if kind == "task" else "requirement",
            state=state if i == "a" else "current",
            chunk=0,
            evidence=dict(quote=quote, start=start, end=start + len(quote), evidence_id=i),
        )

    facts = {"a": fact("a", a, 0), "b": fact("b", b, len(a + gap))}
    card = dict(
        candidate_id="original", kind=kind, title=title, layer=layer, review="track", fact_ids=["b"]
    )
    topic = dict(candidate_id="original")
    layered.complete_pairs([card], [topic], facts, a + gap + b, {kind}, {}, None, None)
    return card, topic


def test_preserve_sequence_and_second_action():
    card, topic = replay(DELAY, EARLY, "task", "DEF填写先按新方式改")
    assert card["title"] == "ABC暂缓修改，DEF填写先按新方式改"
    assert topic["fact_ids"] == card["fact_ids"] == ["a", "b"]
    assert card["data"]["detail"] == DELAY + "\n" + EARLY
    assert topic["title"] == card["data"]["title"] == card["title"]


def test_list_direction_does_not_invent_stoppage_or_job():
    card, topic = replay(IF, THEN, "requirement", "两人都需停止", gap="\n[12:34] 讲话人3：")
    assert card["candidate_id"] == topic["candidate_id"] == "original"
    assert "候选人出现在两人的继任清单" in card["title"]
    assert not any(w in card["title"] for w in ("停止", "主管"))
    assert card["status"] == "needs_review" and not card["default_selected"]
    assert card["data"]["statement"] == IF + "\n" + THEN


@pytest.mark.parametrize(
    "args",
    [dict(gap="另一个项目"), dict(state="conflict"), dict(state="withdrawn"), dict(layer="reference")],
)
def test_do_not_override_unrelated_or_unreviewed(args):
    card, _ = replay(IF, THEN, "requirement", "待核", **args)
    assert "pair_repaired" not in card


@pytest.mark.parametrize(
    "proof,extra,expected",
    [
        ("你就出现在两个人的那个纪任清单里了", "", True),
        ("两个人都得停了", "", False),
        ("出现在两个人的继任清单", "", False),
        ("你就出现在两个人的那个纪任清单里了", "换一个项目。", False),
        ("你就出现在两个人的那个纪任清单里了", "不是", False),
    ],
)
def test_recover_only_verified_part_of_unclear_answer(proof, extra, expected):
    prefix = "[03:00] 讲话人1：" + extra + IF + "\n\n[03:01] 讲话人2："
    text = prefix + THEN
    answer = layered.read_fact(
        dict(line=len(prefix), quote=THEN, role="requirement"), {len(prefix): THEN}, "facts", 1
    )
    facts = {answer["id"]: answer}
    card = dict(
        candidate_id="card",
        kind="requirement",
        title="两人都需停止",
        layer="reference",
        review="unclear",
        before_review="primary",
        review_proof=proof,
        demotion="unclear",
        layer_reason="动作不清",
        fact_ids=list(facts),
    )
    layered.complete_pairs([card], [], facts, text, {"requirement"}, {}, None, None)
    assert (card["layer"] == "primary") == expected
    if expected:
        assert card["review"] == "protected" and card["pair_previous_reason"] == "动作不清"
        assert len(card["evidences"]) == 2
        assert all(text[e["start"] : e["end"]] == e["quote"] for e in card["evidences"])
        assert "停止" not in card["title"]
        assert "demotion" not in card


def test_do_not_repeat_postponement():
    title = "ABC暂不改，DEF填写先按新方式改"
    card, _ = replay(DELAY, EARLY, "task", title)
    assert card["title"] == title and "pair_repaired" not in card


@pytest.mark.parametrize(
    "quote,fragment",
    [
        ("我们下周一再约个", True),
        ("下周一再约个会讨论培训", False),
        ("Would you prefer an interview or have a", True),
        ("Would you prefer an interview or have a meeting?", False),
    ],
)
def test_incomplete_agenda(quote, fragment):
    assert (
        bool(layered.evidence_gap(dict(kind="agenda", title=quote, evidences=[dict(quote=quote)])))
        == fragment
    )


@pytest.mark.parametrize(
    "title,source,ok",
    [
        (
            "达到特定层级可能授予访问权限",
            "if the person is a certain level, we probably give them access",
            True,
        ),
        (
            "达到特定层级可能授予访问权限",
            "if the person is a certain level, we probably do not give them access",
            False,
        ),
        ("达到特定层级可能授予访问权限", "we probably give them access", False),
        (
            "所有层级都可能授予访问权限",
            "if the person is a certain level, we probably give them access",
            False,
        ),
        (
            "达到特定级别授予访问权限",
            "if the person is a certain level, we probably give them access",
            False,
        ),
    ],
)
def test_access_requires_scope_and_modality(title, source, ok):
    assert layered.conditional_access(title, source) is ok


def test_neutral_speaker_keeps_business_numbers():
    assert layered.neutral_speaker("讲话人1要求讲话人2在3月提供初稿") == "受托方需在3月提供初稿"
    assert layered.neutral_speaker("讲话人1下周发出邮件") == "发言人下周发出邮件"
    assert layered.neutral_speaker("提供2份材料") == "提供2份材料"
    assert not layered.grounded_title(layered.neutral_speaker("讲话人2要求讲话人1在3月交付"), "下月交付")


@pytest.mark.parametrize(
    "text",
    [
        "这个功能要支持中文版英文版，然后做成菜单让填写人一步一步录入。",
        "中文到英文翻译自动完成，用户通过卡片逐项确认填写。",
        "固定项目供其他流程引用，由相关人员输入，AI辅助形成摘要。",
        "左侧展示报告信息，右侧为内容，拟向用户提供AI解读。",
    ],
)
def test_separate_verifiable_operations(text):
    fact = layered.read_fact(dict(line=11, quote=text, role="requirement"), {11: text}, "facts", 2)
    facts = {fact["id"]: fact}
    assert layered.separate_operations(facts) == 1
    parts = list(facts.values())
    assert len(parts) == 2 and parts[0]["evidence"]["end"] == parts[1]["evidence"]["start"]
    assert "".join(f["evidence"]["quote"] for f in parts) == text
    assert all(f["split_source"] == fact["evidence"]["evidence_id"] for f in parts)
    assert layered.separate_operations(facts) == 0


@pytest.mark.parametrize("prefix", ["如果", "不要", "除非", "暂缓"])
def test_preserve_conditional_or_negated_operation(prefix):
    text = prefix + "中文到英文翻译自动完成，用户通过卡片逐项确认填写。"
    fact = layered.read_fact(dict(line=0, quote=text, role="requirement"), {0: text}, "facts", 0)
    assert not layered.separate_operations({fact["id"]: fact})


def test_confirmation_role_needs_unambiguous_same_clause():
    title = "若经理不是XCO，最后由x口确认"
    expected = "若经理不是XCO，最后由XCO确认"
    assert (
        layered.confirmed_role_title(title, ["如果经理不是xco，那就是到最后要让x口确认一遍"]) == expected
    )
    for quotes in [
        ["如果经理不是XCO", "最后由x口确认"],
        ["经理不是XCO，那不用让x口确认"],
        ["经理不是CEO，那要让x口确认"],
        ["经理不是XCO，那要让x口确认？"],
    ]:
        assert layered.confirmed_role_title(title, quotes) == title


def test_literal_tenant_requires_supported_context():
    c = dict(kind="agenda", title="本地租户的计划", evidences=[dict(quote="for our local tenants too")])
    assert layered.evidence_gap(c)
    c["evidences"][0]["quote"] += " under the lease"
    assert not layered.evidence_gap(c)
