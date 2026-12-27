"""Regression checks for independent commitments, role boundaries and live risks."""

from app.modules.ai.pipeline import layered


def card(text, i, kind="task"):
    return dict(
        title=text,
        kind=kind,
        candidate_id=str(i),
        evidence_start=i * 100,
        layer="primary",
        evidence_quote=text,
        evidences=[dict(quote=text, start=i * 100, end=i * 100 + len(text), evidence_id=str(i))],
        data={"detail": text},
    )


def test_second_vote_cannot_hide_a_different_deadline_actor_or_unanswered_question():
    cards = [
        card(t, i)
        for i, t in enumerate(
            [
                "本周先给初版估工，月底交付",
                "月底交付原型",
                "指导使用者准备初步分析",
                "准备初步分析",
                "组织外人员能否加入",
                "原名单外人员可以加入",
                "可否委托他人代填",
                "可以选择自动填写",
                "提供初稿吗",
                "可以提供初稿",
                "财务主管最终审批",
                "业务主管最终审批",
            ]
        )
    ]
    for i in (4, 6, 8):
        cards[i]["kind"] = "agenda"

    def call(stage, system, payload):
        if stage == "prioritize":
            return [
                dict(
                    id=i,
                    issue="answered" if i in (5, 7, 9) else "duplicate",
                    anchor=i + 1,
                    reason="同一件事",
                )
                for i in (1, 3, 5, 7, 9, 11)
            ]
        return [
            dict(id=p["id"], decision="merge", proof=p["anchor"]["quotes"][0]) for p in payload["pairs"]
        ]

    layered.prioritize(cards, call, [], verify=True)
    assert [i for i, c in enumerate(cards) if c["layer"] != "primary"] == [8]


def test_unconfirmed_answers_and_conflicting_votes_keep_questions():
    cards = {"1": card("是否可以修改", 1, "agenda"), "2": card("可以修改内容", 2)}
    rows = [dict(id="1", issue="answered", anchor="2")]
    assert not layered.verified_duplicates(rows, cards, lambda *_: [], [])

    def inconsistent(*_):
        return [dict(id=1, decision=d, proof="可以修改内容") for d in ("merge", "separate")]

    assert not layered.verified_duplicates(rows, cards, inconsistent, [])


def test_progress_retains_only_current_obstacles_with_direct_support():
    for q in (
        "上线完成，但人员仍然不足",
        "we still see the shortage of talent",
        "still blocked by the vendor",
        "目前缺少能解读报告的人员",
    ):
        assert layered.active_risk(q)
    for q in (
        "人员不足已解决",
        "目前没有人员短缺",
        "不再缺少设备",
        "没有风险",
        "the shortage was resolved",
        "no shortage of talent",
        "已完成发布",
    ):
        assert not layered.active_risk(q)


def test_authority_needs_own_evidence():
    assert layered.unsupported_authority("CEO最终批准", ["received approval from the GM"])
    assert layered.unsupported_authority("BP负责", ["HRBP handles this"])
    assert not layered.unsupported_authority("CEO最终批准", ["the ceo approves this"])
    assert not layered.unsupported_authority("CEO会议资料", ["the meeting documents"])


def test_progress_only_risk_needs_own_proof_and_does_not_replace_progress():
    q = "系统已上线，但处理人手仍然不足"
    f = layered.read_fact(dict(line=0, role="progress", topic="系统上线", quote=q), {0: q}, "facts", 0)
    facts = {f["id"]: f}
    for proof in ("系统已上线", "人手仍然不足"):
        original = layered.make_card(
            dict(kind="task", title="系统上线", layer="reference"), [f], ["task", "risk"], {}, None, None
        )
        original_layer = original["layer"]
        cards = [original]

        def call(stage, system, payload):
            assert len(payload["cards"]) == 1 and payload["cards"][0]["risk_only"]
            return [
                dict(
                    id=1,
                    decision="track",
                    proof=proof,
                    reason="仍缺人",
                    kind="risk",
                    title="处理人手不足",
                )
            ]

        layered.review_portfolio(cards, [], facts, q, call, [], ["task", "risk"], {}, None, None)
        assert (
            len(cards) == 2
            and cards[0]["progress_only"]
            and cards[0]["layer"] == original_layer != "primary"
        )
        assert cards[1]["layer"] == ("primary" if "不足" in proof else "reference")
        assert cards[1]["kind"] == "risk" and cards[1]["progress_risk"]
        assert cards[1]["data"]["desc"] == q and not cards[1]["default_selected"]
        layered.progress_risks(cards, facts, ["risk"], {}, None, None)
        assert len(cards) == 2


def test_presentation_cannot_erase_an_operational_rule():
    cases = [
        ("层级复核", "review by line level and matrix level"),
        ("按需复查", "run it on the need basis"),
        ("达到职级时拟开放测评权限", "at a certain level we probably give assessment access"),
        ("缩小明细区域", "把这个区域稍微减小一点"),
        ("未见过当事人安排会前访谈", "arrange the interview beforehand"),
        ("向经理沟通决定", "we let the managers know about the result"),
        ("联络业务部门", "回头我们再和业务部门去沟通"),
    ]
    for title, text in cases:
        assert layered.operating_rule(title, [text])
    assert not layered.operating_rule("介绍层级", ["we will talk about the levels"])
    assert not layered.operating_rule("缩小容器", ["感觉这里有点问题"])


def test_retry_requires_unique_exact_quote_reference():
    q = ["已处理完审批", "请主管批准明年方案"]
    assert layered.selected_proof({"quote_index": 2}, q, retry=True) == q[1]
    for i in (0, -1, 3, True, [], None):
        assert not layered.selected_proof({"quote_index": i}, q, retry=True)
    assert not layered.selected_proof({"quote_index": 1}, q, retry=False)
    assert not layered.selected_proof({"quote_index": 1, "proof": "错引"}, q, retry=True)


def test_agenda_alias_is_accepted_only_with_matching_kind_and_valid_source():
    def review(stage, prompt, payload):
        return [
            dict(
                id=x["id"],
                kind=x["kind"],
                decision="agenda",
                title=x["title"],
                reason="请求反馈",
                proof=x["quotes"][0] if x["title"] != "错误引用" else "不存在的原句",
            )
            for x in payload["cards"]
        ]

    cards = []
    for i, (kind, title) in enumerate(
        [("agenda", "评审方案"), ("task", "补充草案"), ("agenda", "错误引用")]
    ):
        x = card("请审核评审方案", i, kind)
        x.update(title=title, progress_only=False, field_evidence={}, evidence_end=50)
        cards.append(x)
    errors = []
    layered.review_portfolio(cards, [], {}, "", review, errors, ["task", "agenda"], {}, None, None)
    assert [x["layer"] for x in cards] == ["primary", "reference", "reference"]
    assert len(errors) == 2


def test_proposal_and_background_rules_need_confirmation_and_never_restore_conflicts():
    for role, quote in [
        ("proposal", "把页面分两页显示"),
        ("background", "only for reference, not for approval"),
        ("progress", "系统可下载数据并支持手动上传报告"),
    ]:
        f = layered.read_fact(dict(line=0, role=role, topic="规则", quote=quote), {0: quote}, "facts", 0)
        proposal = layered.reconsider_analysis(dict(title="规则", layer="analysis"), [f])
        c = layered.make_card(proposal, [f], ["requirement"], {}, None, None)
        assert c and c["layer"] == "reference"
        f["state"] = "superseded"
        assert not layered.make_card(proposal, [f], ["requirement"], {}, None, None)


def test_removal_reason_cannot_itself_affirm_a_rule():
    assert not layered.discardable("narration", "明确逐人填写，属于业务规则。")
    assert not layered.discardable("generic", "无具体业务规则。")
    assert not layered.discardable("presentation", "仅讨论交互方式")
    assert layered.discardable("heading", "仅为章节名称，没有给出适用范围")
    assert not layered.discardable("slogan", "该卡需保留，包含审批职责")


def test_concrete_role_and_output_protect_against_overbroad_rejection():
    for title, quote in [
        ("目标受众是管理层下一级", "the target audience is our board minus one"),
        ("条目逐项确认", "一个卡片一个卡片的去确认去填"),
        ("复用评估结果", "这套结果就复用到这里"),
        ("岗位组由总经理评审", "will be reviewed by the general manager"),
        ("希望发布前获批", "if it could be approved before release"),
    ]:
        assert layered.operating_rule(title, [quote])


def test_utility_screen_keeps_protected_decisions_and_requires_proof():
    cases = [
        ("审批职责", "每年向主管申请批准", "requirement"),
        ("项目受阻", "人员仍然不足", "risk"),
        ("方向建议", "我们要对齐方向", "requirement"),
        ("正式安排", "原文需要交付", "task"),
        ("留待审核", "保持合理节奏", "agenda"),
        ("原文不符", "根据实际实施", "requirement"),
    ]
    rows = []
    for i, (title, q, k) in enumerate(cases):
        x = card(q, i, k)
        x.update(title=title, review="track", layer_reason="原判")
        rows.append(x)

    def call(stage, system, payload):
        assert stage == "utility"
        assert [x["title"] for x in payload["cards"]] == ["方向建议", "留待审核", "原文不符"]
        return [
            dict(id=1, tier="support", proof="对齐方向", reason="仅说明方案目标"),
            dict(id=2, tier="actionable", proof="合理节奏", reason="需保留"),
            dict(id=3, tier="noise", proof="杜撰的内容", reason="无关"),
        ]

    layered.screen_utility(rows, call, [])
    assert [x["title"] for x in rows if x["layer"] != "primary"] == ["方向建议"]
    assert rows[2]["layer_reason"] == "仅说明方案目标"


def test_active_resource_gap_is_not_secondary_to_a_project():
    q = "I don't think currently in the organization have enough people who can actually interpret reports"
    assert layered.active_risk(q)
    c = card(q, 1, "risk")
    c.update(review="track", title="解读人员不足")
    layered.screen_utility([c], lambda *_: (_ for _ in ()).throw(AssertionError()), [])
    assert c["layer"] == "primary"
    assert layered.risk_title("新项目", ["we still see a shortage of talent"]) == "人才短缺：新项目"
    assert layered.risk_title("人才不足", ["shortage of talent"]) == "人才不足"
    assert layered.risk_title("依赖交付", ["the shortage was resolved"]) == "依赖交付"


def test_deliverables_and_eligibility_are_not_supporting_details():
    for title, quote in [
        ("约时间查看方案", "let's arrange another time to look into the details"),
        ("名单外候选人", "他之前不在这个名单，可以临时加入"),
        ("报告比较展示", "放在一起对比一下"),
        ("培养任务", "we will plan the annual cycle"),
    ]:
        assert layered.operating_rule(title, [quote])
