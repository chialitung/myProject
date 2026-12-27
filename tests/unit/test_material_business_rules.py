"""Business constraints should survive a generic summary or a change of speaker."""

import pytest

from app.modules.ai.pipeline import layered


@pytest.mark.parametrize(
    "title,quote",
    [
        ("数量由模板决定，不设上限", "模板有几项就几项，不限制"),
        ("拟将附件移至下一页", "附件部分再翻一页"),
        ("两个角色功能相同", "两个角色检查，功能都是一样的"),
        ("先核对后复核", "先由部门核对，然后由总部复核"),
        ("是否确认由主管决定", "让主管决定要不要确认"),
        ("模板匹配", "提示词要有匹配框架"),
    ],
)
def test_independent_rule_survives_exposition_vote(title, quote):
    assert layered.independent_rule(title, [quote])
    assert not layered.independent_rule(title, ["这是一次简单的演示"])
    card = dict(
        layer="primary",
        candidate_id="rule",
        evidence_start=0,
        layer_reason="规则",
        kind="requirement",
        title=title,
        evidences=[dict(quote=quote)],
    )
    layered.select_independent(
        [card],
        [],
        lambda *_: [dict(id=1, issue="exposition", proof=quote, reason="只是举例")],
        {},
    )
    assert card["layer"] == "primary"


def test_pair_condition_and_adjacent_request_without_swallowing_real_harm():
    def pair(text, offset=12, state="current"):
        return [
            (dict(kind="risk"), [dict(state=state, evidence=dict(quote=text, start=0, end=len(text)))]),
            (
                dict(kind="agenda"),
                [
                    dict(
                        state="current",
                        evidence=dict(
                            quote="对，就是你能不能保持个灵活性啊",
                            start=len(text) + offset,
                            end=len(text) + offset + 14,
                        ),
                    )
                ],
            ),
        ]

    normal = "万一新用户不在名册里"
    joined = layered.join_exception_requests(pair(normal), {})
    assert len(joined) == 1 and joined[0][0]["kind"] == "requirement"
    assert len(joined[0][1]) == 2
    for rows in (
        pair(normal, 500),
        pair(normal, state="withdrawn"),
        pair(normal + "已经造成损失"),
        pair("当前名册不足"),
        pair("系统没有异常"),
    ):
        assert layered.join_exception_requests(rows, {}) == rows


def test_approval_needs_action_and_correct_direction():
    assert layered.unsupported_authority("P可决定是否使用", ["让p"])
    assert layered.unsupported_authority("GM最终批准", ["GM提交，CEO批准"])
    assert not layered.unsupported_authority("CEO最终批准", ["GM提交，CEO批准"])
    assert layered.unsupported_authority("由GM审批", ["proposed by GM and approved by the CEO"])
    vote = dict(bindings=[dict(role="approver", term="GM", quote_index=1)])
    assert not layered.role_bindings(vote, ["GM participates in calibration"])
    assert layered.role_bindings(vote, ["approved by GM"])


def test_recap_needs_a_kept_anchor():
    cards = [
        dict(
            layer="primary",
            candidate_id=str(i),
            evidence_start=i,
            layer_reason="概述",
            kind="requirement",
            title="介绍方案",
            evidences=[dict(quote="介绍项目方案")],
        )
        for i in range(3)
    ]
    votes = [
        dict(id=i, issue="recap", proof="介绍项目方案", reason="概述", anchor=a)
        for i, a in [(1, "0"), (2, "3"), (3, "2")]
    ]
    layered.select_independent(cards, [], lambda *_: votes, {})
    assert [c["layer"] for c in cards] == ["primary", "reference", "primary"]


def test_split_only_matching_positive_negative_conditions():
    def pair(second):
        return [dict(evidence=dict(quote=q)) for q in ("如果经办人是AB就无需检查", second)]

    assert len(layered.confirmation_branches(pair("如果经办人不是AB，最后需再确认"))) == 2
    assert layered.confirmation_branches(pair("如果经办人不是ABC，最后需再确认")) is None
    assert layered.confirmation_branches(pair("如果经办人不是AB，在首页展示")) is None
    assert layered.confirmation_branches([]) is None


def test_repeated_concern_keeps_uncertainty():
    concern = "我们现在好慢啊，真的很慢"
    assert layered.repeated_concern(concern)
    assert layered.independent_rule("多次反映速度慢，具体环节待核实", [concern])
    for phrase in (
        "之前好慢，现在很慢的问题已解决",
        "很慢吗",
        "如果很慢，又太慢了",
        "接口响应好慢，加载很慢",
    ):
        assert not layered.repeated_concern(phrase)


def test_read_access_is_distinct_from_edit_access():
    source = dict(title="上传内容仅给管理员查看", evidences=[dict(quote="只给管理员查看")])
    target = dict(title="管理员编辑上传内容", evidences=[dict(quote="管理员编辑")])
    assert layered.distinct_scope(source, target)


@pytest.mark.parametrize(
    "quote,kind,title,expected",
    [
        ("已有一键填报的功能，是否使用让p决定", "requirement", "P可决定是否使用", "reference"),
        ("已有一键填报的功能，让p决定", "requirement", "P可决定是否使用", "requirement"),
        ("没有一键填报的功能，让p决定", "requirement", "P可决定是否使用", "reference"),
        ("maybe schedule a meeting during the conference", "task", "拟安排闭门会议", "agenda"),
        ("we will arrange a meeting during the conference", "task", "安排闭门会议", "task"),
    ],
)
def test_role_and_intent_review(quote, kind, title, expected, monkeypatch):
    fact = layered.read_fact(
        dict(line=0, topic=title, role="requirement", quote=quote), {0: quote}, "facts", 0
    )

    def make(row, *_):
        return dict(
            row,
            candidate_id="c",
            fact_ids=[fact["id"]],
            field_evidence={},
            progress_only=False,
            evidence_start=0,
            evidence_end=len(quote),
            evidences=[fact["evidence"]],
        )

    monkeypatch.setattr(layered, "make_card", make)
    c = make(dict(kind=kind, title=title, layer="primary"))

    def review(*args):
        return [dict(id=1, title=title, kind=kind, decision="track", proof=quote, reason="原文明确")]

    layered.review_portfolio(
        [c],
        [],
        {fact["id"]: fact},
        quote,
        review,
        [],
        ["task", "requirement", "agenda"],
        None,
        None,
        None,
    )
    if expected == "reference":
        assert c["layer"] == "reference"
    else:
        assert (c["kind"], c["layer"]) == (expected, "primary")
        if expected == "requirement":
            assert "一键填报" in c["title"] and "P" not in c["title"] and not c["role_bindings"]


@pytest.mark.parametrize(
    "question,reply,link",
    [
        ("应该选择原岗位还是拟任岗位？", "对，就是拟任岗位。", True),
        ("应该选择原岗位还是拟任岗位？", "不是拟任岗位。", False),
        ("应该选择原岗位还是拟任岗位？", "拟任岗位和原岗位都可以。", False),
        ("多个岗位都选吗？是原岗位还是拟任岗位？", "对，就是拟任岗位。", False),
        ("原岗位还是拟任岗位？", "应该选择哪一个？", False),
        ("原岗位还是拟任岗位？", "对，就是上面说的。", False),
    ],
)
def test_only_an_explicit_choice_resolves_a_question(question, reply, link):
    def card(key, kind, quote, start):
        return dict(
            candidate_id=key,
            kind=kind,
            title="审批人所属岗位" + quote,
            layer="primary",
            evidence_start=start,
            evidences=[dict(quote=quote, end=start + len(quote))],
        )

    q = card("question", "agenda", question, 1)
    answer = card("choice", "requirement", reply, 31)
    layered.resolve_direct_answers([answer, q])
    assert (q["layer"] == "reference") == link
    assert answer["layer"] == "primary"
    if link:
        assert q["related_primary"] == "choice" and q["demotion_proof"] == reply


def test_shared_execution_requires_close_evidence():
    def fact(start, text):
        return dict(evidence=dict(start=start, end=start + len(text), quote=text))

    a = fact(0, "Receiving unit will also take ownership of the development plan")
    b = fact(73, "Both of them will contribute to the execution of the IDP")
    assert layered.shared_execution(a, b)
    assert not layered.shared_execution(a, fact(73, "Both of them will not execute the IDP"))
    assert not layered.shared_execution(a, fact(750, b["evidence"]["quote"]))
    assert not layered.shared_execution(fact(0, "They also take ownership of releases"), b)


def test_same_quote_does_not_make_the_proposer_an_approver():
    vote = dict(bindings=[dict(role="approver", term=x, quote_index=1) for x in ["GM", "CEO"]])
    assert [
        x["term"] for x in layered.role_bindings(vote, ["proposed by GM and approved by the CEO"])
    ] == ["CEO"]


def test_contact_role_requires_local_evidence():
    original = "如需协助，由HR线下联系"
    assert layered.contact_without_actor(original, ["由HR在线下联系"]) == original
    assert (
        layered.contact_without_actor(original, ["他们自己线下联系"]) == "如需协助，由相关人员线下联系"
    )
    assert layered.contact_without_actor(original, ["由HRBP线下联系"]) != original


@pytest.mark.parametrize(
    "is_change,reply,linked",
    [
        (False, "对，好，去掉。", True),
        (True, "都不会有了，对好那都去掉嗯。", True),
        (True, "对，但是有例外。", False),
        (True, "对，其他部门先不改。", False),
        (True, "对，保留。", False),
    ],
)
def test_short_assent_keeps_original_correction(is_change, reply, linked):
    from copy import deepcopy

    def card(index, quote):
        return dict(
            kind="requirement",
            title="删除旧入口",
            layer="primary",
            candidate_id=str(index),
            evidence_start=index,
            data={"statement": quote},
            evidences=[dict(start=index, end=index + len(quote), quote=quote, evidence_id=str(index))],
        )

    anchor = card(1, "旧入口要删掉。")
    anchor["is_change"] = is_change
    before = deepcopy(anchor)
    other = card(14, reply)
    layered.collapse_assents([anchor, other])
    assert (other["layer"] == "reference") == linked
    assert other["evidences"][0]["quote"] == reply
    if linked:
        assert other["related_primary"] == anchor["candidate_id"]
    if is_change:
        assert anchor == before


def test_remove_assignments_not_supported_by_local_action():
    def card(i, title, quote, term):
        return dict(
            candidate_id=i,
            title=title,
            layer_reason=title,
            layer="primary",
            data=dict(title=title),
            evidences=[dict(quote=quote)],
            role_bindings=[dict(role="actor", term=term, quote_index=1)],
        )

    pool = card(1, "由现有候选人选择候选人", "已有的候选人让他去选", "候选人")
    recipient = card(2, "向BP分发任务", "我们把任务分发给BP", "BP")
    actor = card(3, "由BP选择人员", "BP从现有人员中选择", "BP")
    actor2 = card(4, "发给经理审批", "发给经理审批", "经理")
    topics = [dict(candidate_id=1)]
    layered.check_assignment_direction([pool, recipient, actor, actor2], topics)
    assert pool["title"] == pool["data"]["title"] == topics[0]["title"]
    assert "选择人待核实" in pool["title"] and not pool["role_bindings"]
    assert not recipient["role_bindings"] and recipient["title"] == "向BP分发任务"
    assert actor["role_bindings"] and actor2["role_bindings"]


def test_local_difference_needs_review_without_asserting_adoption():
    def review(text):
        return layered.reconsider_analysis(
            dict(layer="analysis"),
            [dict(state="current", role="background", evidence=dict(quote=text))],
        )

    assert review("Our local standard for assessment is different from the global one.")["uncertain"]
    assert review("We follow the same local standard.")["layer"] == "analysis"


@pytest.mark.parametrize(
    "second, kind, expected",
    [
        ("aside", "task", "reference"),
        ("aside", "risk", "primary"),
        ("exposition", "task", "primary"),
        ("keep", "task", "primary"),
    ],
)
def test_aside_needs_two_votes_before_overriding_date(second, kind, expected):
    quote = "下周确定团建的餐厅"
    card = dict(
        layer="primary",
        candidate_id="c",
        evidence_start=3,
        layer_reason="有日期",
        kind=kind,
        title=quote,
        evidences=[dict(quote=quote)],
    )

    def vote(_, system, payload):
        assert "审核流程" in payload["sections"]
        return [
            dict(
                id="1",
                issue=second if system == layered.prompt.DECISION_CHECK else "aside",
                proof=quote,
                reason="与审核流程无关的临时插话",
            )
        ]

    topics = [dict(candidate_id="c", heading="审核流程")]
    votes = layered.select_independent([card], topics, vote, {})
    assert card["layer"] == "primary"
    layered.select_independent([card], topics, vote, {}, final=True, prior_asides=votes)
    assert card["layer"] == expected


@pytest.mark.parametrize(
    "first_proof, protection",
    [
        ("无关内容", {}),
        (None, {}),
        ("下周", {}),
        ("下周确认", {"role_bindings": [{"role": "actor", "term": "采购组"}]}),
        ("下周确认", {"is_change": True}),
        ("下周确认", {"progress_risk": True}),
    ],
)
def test_unverified_aside_does_not_override_date(first_proof, protection):
    card = dict(
        layer="primary",
        candidate_id="c",
        evidence_start=0,
        kind="task",
        layer_reason="待跟进",
        title="确认方案",
        evidences=[dict(quote="采购组下周确认方案")],
        **protection,
    )

    def vote(_, system, payload):
        proof = first_proof if system == layered.prompt.FOCUS else "下周确认"
        return [None, {}, dict(id=1, issue="aside", proof=proof, reason="临时插话")]

    votes = layered.select_independent([card], [], vote, {})
    assert votes == ({"c"} if protection.get("role_bindings") else set())
    layered.select_independent([card], [], vote, {}, final=True, prior_asides=votes)
    assert card["layer"] == "primary"


def test_cross_references_cannot_hide_both_changes():
    cards = [
        dict(
            candidate_id=str(i),
            evidence_start=i,
            layer="primary",
            kind="requirement",
            title="调整分类",
            layer_reason="调整",
            evidences=[dict(quote="替换原有的分类")],
        )
        for i in (1, 2)
    ]

    def votes(*_):
        return [
            dict(id=i, issue="exposition", proof="替换原有的分类", reason=f"已由第{3 - i}条覆盖")
            for i in (1, 2)
        ]

    layered.select_independent(cards, [], votes, {})
    assert all(c["layer"] == "primary" for c in cards)


def test_title_needs_both_ownership_and_execution():
    quotes = ["the receiving part will also take ownership of his plan", "both of them will execute it"]
    assert layered.omissions("接收方共同承担执行", quotes)
    assert not layered.omissions("接收方共同负责并执行", quotes)


@pytest.mark.parametrize(
    "quote, expected",
    [
        ("我们需要在五月启动前要有这个清单", True),
        ("排版我们还要再改，先把功能放进去", True),
        ("现在改来不及，放以后改，当前版本先改掉", True),
        ("每月启动前要有这个清单", False),
        ("不需要在5月上线前提供名单", False),
        ("如果要在5月之前提交报告怎么办？", False),
    ],
)
def test_one_time_deliverable(quote, expected):
    assert layered.one_time_delivery(quote) is expected


def test_condition_and_event_time_are_not_interchangeable():
    fix = layered.relation_text
    title = "继任或跨分支目标情形下，接收方共同执行"
    quote = "if he has a succession, maybe with a target goal in another branch"
    assert "或" not in fix(title, quote)
    assert fix(title, "succession or a target in another branch") == title
    title = "周三会议前演练"
    assert fix(title, "in our planning meeting we will run a simulation") == "周三会议上演练"
    assert fix(title, "before the meeting we run a simulation") == title


def test_enumeration_requires_explicit_third_member():
    assert layered.third_member("第三个就是演练，按照这三个开头") == "演练"
    assert not layered.third_member("第三个就是演练，不按这三个开头")
    assert not layered.third_member("第四个就是演练，按照这三个开头")


@pytest.mark.parametrize("gap,expected", [(15, True), (110, False)])
def test_enumeration_preserves_evidence_and_scope(gap, expected):
    def card(i, title, quote, start):
        return dict(
            candidate_id=i,
            layer="primary",
            kind="requirement",
            title=title,
            data={"title": title},
            layer_reason="分类",
            evidence_start=start,
            evidence_end=start + len(quote),
            evidences=[dict(evidence_id=i, start=start, end=start + len(quote), quote=quote)],
        )

    first = card(1, "培训表分为“自学”和“讨论”两类，限内部", "培训表分成自学和讨论", 0)
    last = card(2, "培训表增加演练", "第三个就是演练，按照这三个开头", first["evidence_end"] + gap)
    topics = [dict(candidate_id=1)]
    layered.reconcile_relations([first, last], topics)
    assert (last["layer"] == "reference") == expected
    if expected:
        assert last["related_primary"] == 1 and len(first["evidences"]) == 2
        assert (
            first["title"].endswith("限内部")
            and "演练" in first["title"] == first["data"]["title"] == topics[0]["title"]
        )


def test_current_mixed_decision_and_progress_need_review():
    members = [
        dict(
            state="current",
            role=r,
            evidence={"quote": "local standards are different from headquarters"},
        )
        for r in ("decision", "progress")
    ]
    row = {"layer": "analysis"}
    assert layered.reconsider_analysis(row, members)["layer"] == "primary"
    members[0]["state"] = "superseded"
    assert layered.reconsider_analysis(row, members) == row


def test_scope_exclusion_separate_from_actual_harm():
    assert layered.excluded_scope("none was covered in either of the parts")
    assert not layered.excluded_scope("none was covered in either of the parts, causing a delay")


def test_repeated_concern_must_be_current_and_same_speaker():
    text = "讲话人3：我们现在好慢啊\n讲话人2：嗯\n讲话人3：现在好慢，"
    fact = layered.missed_concern(text, {})
    assert fact["evidence"]["quote"] in text
    assert not layered.missed_concern(text, {fact["id"]: fact})
    assert not layered.missed_concern(text.replace("讲话人3", "讲话人4", 1), {})
    assert not layered.missed_concern(text + "已经恢复", {})


def test_scope_guess_stays_unconfirmed():
    assert "拟纳入" not in layered.relation_text(
        "尚未覆盖，拟纳入本次范围", "none was covered in either. I guess this is more into the scope"
    )


@pytest.mark.parametrize(
    "kind,quote,expected",
    [
        ("agenda", "回头我们再和教育方面聊这个事", "task"),
        ("agenda", "回头我们是否再和教育方面沟通？", "agenda"),
        ("task", "复杂的工具以后再设计，现在先不做，先让业务先用简单工具", "requirement"),
        ("task", "今天先给客户演示，以后再设计", "task"),
    ],
)
def test_delivery_intent(kind, quote, expected):
    assert layered.delivery_intent(kind, quote) == expected


def test_selection_remains_open():
    assert layered.independent_rule("内部模型具体选型未定", ["还没有定具体哪个模型"])
    assert not layered.independent_rule("确认模型选型", ["已经选定了具体模型"])


@pytest.mark.parametrize("index,expected", [(1, "primary"), (2, "reference"), (True, "reference")])
def test_isolated_review_requires_valid_source_index(index, expected):
    quote = "必须记录审批范围"
    fact = layered.read_fact(dict(line=0, quote=quote, role="requirement"), {0: quote}, "facts", 0)
    card = dict(
        layer="primary",
        kind="requirement",
        candidate_id="a",
        fact_ids=[fact["id"]],
        title=quote,
        evidences=[fact["evidence"]],
        evidence_start=0,
        evidence_end=len(quote),
        progress_only=False,
        field_evidence={},
    )
    calls = []

    def call(stage, prompt, data):
        calls.append(prompt)
        if len(calls) < 3:
            return []
        assert data["cards"][0]["title"] == ""
        return [
            dict(
                id=1,
                title=quote,
                decision="track",
                kind="requirement",
                reason="明确范围",
                quote_index=index,
            )
        ]

    errors = []
    layered.review_portfolio(
        [card], [], {fact["id"]: fact}, quote, call, errors, ["requirement"], None, None, None
    )
    assert len(calls) == 3 and card["layer"] == expected
    assert card["review_failures"] == ["vote_or_proof"] * (3 if errors else 2)
    assert bool(errors) == (expected == "reference")


def test_recapped_exclusion_keeps_verbatim_evidence():
    def card(i, quote):
        return dict(
            candidate_id=str(i),
            kind="requirement",
            layer="primary",
            title=quote,
            layer_reason="规则",
            data={},
            evidence_start=i * 50,
            evidences=[dict(quote=quote, evidence_id=str(i), start=i * 50, end=i * 50 + len(quote))],
        )

    cards = [card(1, "确认页只显示需调整的内容"), card(2, "不展示已经达标的内容")]
    layered.select_independent(
        cards,
        [],
        lambda *_: [dict(id=2, anchor=1, issue="recap", reason="同范围要求", proof=cards[1]["title"])],
        {},
    )
    assert cards[1]["related_primary"] == "1"
    assert cards[1]["title"] in cards[0]["data"]["statement"]
