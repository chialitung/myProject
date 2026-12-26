from __future__ import annotations

import json
from datetime import UTC, datetime

from app.modules.ai.jsonutil import sha256_hex
from app.modules.records.application.handlers import create_record
from app.modules.records.queries import get_record_detail
from app.modules.requirements.application.service import save_requirement
from app.platform.db import engine

TABLES = (
    "records",
    "record_links",
    "requirements",
    "requirement_links",
    "requirement_record_links",
    "modules",
    "ai_material_applications",
    "ai_material_documents",
    "ai_material_evidences",
    "audit_log",
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _seed_base(ctx):
    with ctx.uow() as uow:
        uow.execute("INSERT OR IGNORE INTO modules (id, name, order_no) VALUES (1, '支付模块', 1)")
        uow.execute("INSERT OR IGNORE INTO stages (id, module_id, seq, stage_key, name, order_no) VALUES (1, 1, 1, 'dev', '开发实施', 1)")
        create_record(uow, "task", {
            "id": 101, "title": "支付接口联调", "status": "todo", "module_id": 1, "stage_id": 1,
            "owner": "张三", "detail": "原联调详情", "due_date": "2026-12-30",
        })
        create_record(uow, "task", {
            "id": 102, "title": "支付接口测试", "status": "todo", "module_id": 1, "stage_id": 1,
            "owner": "李四", "detail": "测试详情", "due_date": "2026-12-29",
        })
        create_record(uow, "risk", {
            "id": 201, "title": "接口延期风险", "status": "open", "module_id": 1,
            "desc": "第三方接口可能延期", "action": "提前联调",
        })
        uow.execute(
            "INSERT INTO record_links (src_kind, src_id, dst_kind, dst_id, type, progress_key, created_at) "
            "VALUES ('task', 101, 'task', 102, 'depends', '', ?)",
            (_now(),),
        )
        save_requirement(uow, {
            "id": "Q1", "module_id": 1, "title": "支付需求一", "requester": "张三",
            "proposed_at": "2026-12-01", "description": "需求一描述", "status": "review",
            "version": "", "reason": "",
        }, [], True)
        save_requirement(uow, {
            "id": "Q2", "module_id": 1, "title": "支付需求二", "requester": "李四",
            "proposed_at": "2026-12-02", "description": "需求二描述", "status": "review",
            "version": "", "reason": "",
        }, [{"from": "Q1", "to": "Q2", "type": "depends"}], True)
        uow.execute(
            "INSERT INTO requirement_record_links (id, requirement_id, target_kind, target_id, type, evidence_id, created_at) "
            "VALUES ('rrl_seed_1', 'Q1', 'risk', '201', 'affects', 'ev_seed', ?)",
            (_now(),),
        )


def _job_payload() -> dict:
    cands = [
        {
            "candidate_id": "c_create", "kind": "task", "status": "accepted",
            "data": {
                "kind": "task", "title": "新增支付回归测试", "owner": "王五",
                "stage_id": 1, "module_id": 1, "due_date": "2026-12-28", "detail": "回归测试详情",
            },
        },
        {
            "candidate_id": "c_update", "kind": "task", "operation": "update", "status": "accepted",
            "data": {
                "kind": "task", "target_id": 101, "title": "支付接口联调-改", "owner": "赵六",
                "detail": "原联调详情", "due_date": "2026-12-30",
            },
        },
        {
            "candidate_id": "c_link", "kind": "risk", "operation": "link", "status": "needs_review",
            "data": {"kind": "risk", "target_ref": "risk:201", "title": "链接候选标题不应写入"},
        },
        {
            "candidate_id": "c_req_update", "kind": "requirement", "operation": "update", "status": "accepted",
            "data": {"kind": "requirement", "target_requirement_id": "Q1", "title": "支付需求一-修订"},
        },
        {
            "candidate_id": "c_bad_target", "kind": "task", "operation": "update", "status": "accepted",
            "data": {"kind": "task", "target_id": "abc", "owner": "钱七"},
        },
        {
            "candidate_id": "c_missing_target", "kind": "task", "operation": "link", "status": "accepted",
            "data": {"kind": "task", "ref_id": 999999},
        },
        {
            "candidate_id": "c_unsupported_kind", "kind": "module", "operation": "link", "status": "accepted",
            "data": {"kind": "module", "target_id": 1, "name": "不应新建模块"},
        },
    ]
    rejected = [
        {
            "candidate_id": "c_rejected", "kind": "task", "status": "rejected",
            "data": {"kind": "task", "title": "被拒候选任务", "stage_id": 1, "module_id": 1},
        }
    ]
    return {
        "candidates": cands,
        "rejected_candidates": rejected,
        "material_date": "2026-12-10",
        "relations": [
            {"src": "task:101", "dst": "task:102", "type": "depends_on", "evidence_id": "ev_r1"},
            {"src": "task:102", "dst": "task:101", "type": "depends_on", "evidence_id": "ev_r2"},
            {"src": "c_link", "dst": "requirement:Q1", "type": "affects", "evidence_id": "ev_r3"},
            {"src": "c_req_update", "dst": "Q2", "type": "depends_on", "evidence_id": "ev_r4"},
            {"src": "c_create", "dst": "requirement:Q1", "type": "realizes", "evidence_id": "ev_r5"},
        ],
    }


def _seed_job(ctx, job_id: str = "job-review-1", result: dict | None = None) -> str:
    conn = engine.connect(ctx.db_path)
    try:
        now = _now()
        conn.execute(
            "INSERT INTO job_queue (id, kind, payload_json, status, run_at, progress, result_json, created_at, updated_at) "
            "VALUES (?, 'ai.material', '{}', 'succeeded', ?, 1, ?, ?, ?)",
            (job_id, now, json.dumps(result if result is not None else _job_payload(), ensure_ascii=False), now, now),
        )
    finally:
        conn.close()
    return job_id


def _snapshot(conn) -> tuple[int, dict[str, int]]:
    rev = int(conn.execute("SELECT revision FROM workspace_meta WHERE id = 1").fetchone()[0])
    counts = {t: int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in TABLES}
    return rev, counts


def test_review_preview_create_update_link_and_diff(client, app, tmp_path):
    assert tmp_path is not None
    ctx = app.state.ctx
    _seed_base(ctx)
    jid = _seed_job(ctx)

    r = client.post("/api/v2/ai/material/review-preview", json={"job_id": jid})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["job_id"] == jid
    by_cid = {it["candidate_id"]: it for it in data["items"]}
    assert "c_rejected" in by_cid and len(by_cid) == 8

    for it in data["items"]:
        for key in ("candidate_id", "kind", "operation", "target", "before", "after", "diff", "existing_relations", "issues", "duplicates", "can_apply"):
            assert key in it
        for rel in it["existing_relations"]:
            assert set(("src", "dst", "type", "src_label", "dst_label")).issubset(rel)

    c_create = by_cid["c_create"]
    assert c_create["operation"] == "create" and c_create["before"] == {}
    assert c_create["after"]["title"] == "新增支付回归测试" and c_create["target"] is None
    assert c_create["can_apply"] is True and isinstance(c_create["duplicates"], list)

    c_update = by_cid["c_update"]
    assert c_update["operation"] == "update" and c_update["can_apply"] is True
    assert c_update["target"] == {"kind": "task", "id": 101, "title": "支付接口联调"}
    assert c_update["before"]["title"] == "支付接口联调" and c_update["before"]["owner"] == "张三"
    assert c_update["after"]["title"] == "支付接口联调-改" and c_update["after"]["owner"] == "赵六"
    diff_map = {d["field"]: d for d in c_update["diff"]}
    assert diff_map["title"] == {"field": "title", "label": "标题", "before": "支付接口联调", "after": "支付接口联调-改"}
    assert diff_map["owner"]["after"] == "赵六"
    # 101 -> 102 depends link exists on target with readable labels
    assert any(
        rel["src"] == "task:101" and rel["dst"] == "task:102" and rel["type"] == "depends"
        and rel["src_label"] == "支付接口联调" and rel["dst_label"] == "支付接口测试"
        for rel in c_update["existing_relations"]
    )

    c_link = by_cid["c_link"]
    assert c_link["operation"] == "link" and c_link["can_apply"] is True
    assert c_link["target"]["id"] == 201 and c_link["target"]["title"] == "接口延期风险"
    assert c_link["before"] == c_link["after"] and c_link["diff"] == []
    assert any(
        rel["dst"] == "requirement:Q1" and rel["type"] == "affects"
        and rel["src_label"] == "接口延期风险" and rel["dst_label"] == "支付需求一"
        for rel in c_link["existing_relations"]
    )

    req_upd = by_cid["c_req_update"]
    assert req_upd["operation"] == "update" and req_upd["can_apply"] is True
    assert req_upd["target"]["title"] == "支付需求一"
    assert req_upd["before"]["title"] == "支付需求一" and req_upd["after"]["title"] == "支付需求一-修订"
    assert any(d["field"] == "title" and d["label"] == "标题" for d in req_upd["diff"])
    assert any(rel["src"] == "requirement:Q1" and rel["dst"] == "requirement:Q2" and rel["src_label"] == "支付需求一" for rel in req_upd["existing_relations"])

    # Invalid targets become per-item issues, never a 500
    assert by_cid["c_bad_target"]["can_apply"] is False and by_cid["c_bad_target"]["issues"]
    assert by_cid["c_bad_target"]["issues"][0]["field"] and "severity" in by_cid["c_bad_target"]["issues"][0]
    assert by_cid["c_missing_target"]["can_apply"] is False and by_cid["c_missing_target"]["issues"]
    assert by_cid["c_unsupported_kind"]["can_apply"] is False

    # Relations: labels and real existence (incl. candidate update/link endpoints)
    rels = data["relations"]
    assert len(rels) == 5
    for rel in rels:
        assert set(("src", "dst", "type", "evidence_id", "src_label", "dst_label", "exists")).issubset(rel)
    assert rels[0]["exists"] is True and rels[0]["src_label"] == "支付接口联调" and rels[0]["dst_label"] == "支付接口测试"
    assert rels[1]["exists"] is False
    assert rels[2]["exists"] is True and rels[2]["dst_label"] == "支付需求一"
    assert rels[3]["exists"] is True and rels[3]["dst_label"] == "支付需求二"
    assert rels[4]["exists"] is False and rels[4]["src_label"] == "新增支付回归测试"


def test_review_preview_selected_overrides_and_readonly(client, app, tmp_path):
    ctx = app.state.ctx
    _seed_base(ctx)
    jid = _seed_job(ctx)

    with engine.connection(ctx.db_path, readonly=True) as conn:
        before = _snapshot(conn)

    r1 = client.post("/api/v2/ai/material/review-preview", json={"job_id": jid})
    assert r1.status_code == 200
    r2 = client.post("/api/v2/ai/material/review-preview", json={
        "job_id": jid,
        "selected": [
            {"candidate_id": "c_create", "overrides": {"operation": "update", "target_id": 101, "title": "覆盖后的标题"}},
            {"candidate_id": "c_rejected"},
            {"candidate_id": "unknown-cid"},
        ],
    })
    assert r2.status_code == 200, r2.text
    items = r2.json()["data"]["items"]
    assert len(items) == 3
    it0 = items[0]
    assert it0["operation"] == "update" and it0["target"]["id"] == 101
    assert it0["before"]["title"] == "支付接口联调" and it0["after"]["title"] == "覆盖后的标题"
    assert items[1]["candidate_id"] == "c_rejected"
    assert items[2]["can_apply"] is False and items[2]["issues"]

    # selected=[] returns empty items; missing job -> 404; missing job_id -> 422
    r3 = client.post("/api/v2/ai/material/review-preview", json={"job_id": jid, "selected": []})
    assert r3.status_code == 200 and r3.json()["data"]["items"] == []
    assert client.post("/api/v2/ai/material/review-preview", json={"job_id": "no-such"}).status_code == 404
    assert client.post("/api/v2/ai/material/review-preview", json={}).status_code == 422

    with engine.connection(ctx.db_path, readonly=True) as conn:
        after = _snapshot(conn)
    assert before == after


def test_material_apply_record_update_and_link(client, app, tmp_path):
    ctx = app.state.ctx
    _seed_base(ctx)
    jid = _seed_job(ctx)

    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev0, cnt0 = _snapshot(conn)
    headers = {"If-Match": f"rev-{rev0}", "Idempotency-Key": f"mat-upd-link-{jid}"}
    r = client.post("/api/v2/ai/material/apply", json={
        "job_id": jid,
        "selected": [
            {"candidate_id": "c_update"},
            {"candidate_id": "c_link"},
            {"candidate_id": "c_bad_target"},
            {"candidate_id": "c_missing_target"},
            {"candidate_id": "c_unsupported_kind"},
            {"candidate_id": "c_create", "overrides": {"operation": "delete", "target_id": 101}},
        ],
    }, headers=headers)
    assert r.status_code == 200, r.text
    res = {x["candidate_id"]: x for x in r.json()["data"]["results"]}
    assert res["c_update"]["status"] == "applied" and res["c_update"]["operation"] == "update"
    assert res["c_update"]["target_id"] == "101"
    assert res["c_link"]["status"] == "applied" and res["c_link"]["operation"] == "link"
    assert res["c_link"]["target_id"] == "201"
    for cid in ("c_bad_target", "c_missing_target", "c_unsupported_kind"):
        assert res[cid]["status"] == "failed", (cid, res[cid])

    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev1, cnt1 = _snapshot(conn)
        d101 = get_record_detail(conn, "task", 101)
        rec101 = (d101["title"], d101["owner"], d101["detail"])
        assert "target_id" not in (d101.get("extra") or d101)
        extra_row = conn.execute("SELECT extra_json FROM records WHERE id = 101").fetchone()
        assert extra_row is None or not extra_row[0] or "target_id" not in json.loads(extra_row[0])
        rec201 = conn.execute("SELECT title, owner FROM records WHERE id = 201 AND kind = 'risk'").fetchone()
        maps = {
            row[0]: (row[1], row[2]) for row in conn.execute(
                "SELECT candidate_id, operation, target_id FROM ai_material_applications WHERE job_id = ?", (jid,)
            ).fetchall()
        }
    # No new records/modules created: only 2 record updates/links, failed candidates wrote nothing
    assert cnt1["records"] == cnt0["records"]
    assert cnt1["modules"] == cnt0["modules"]
    assert rec101[0] == "支付接口联调-改" and rec101[1] == "赵六" and rec101[2] == "原联调详情"
    assert rec201[0] == "接口延期风险"
    assert maps["c_update"] == ("update", "101") and maps["c_link"] == ("link", "201")
    assert "c_bad_target" not in maps and "c_unsupported_kind" not in maps
    assert rev1 > rev0



def test_material_apply_risk_and_agenda_update(client, app, tmp_path):
    ctx = app.state.ctx
    _seed_base(ctx)
    with ctx.uow() as uow:
        create_record(uow, "agenda", {
            "id": 301, "title": "原评审事项", "status": "open", "module_id": 1,
            "agenda_type": "report", "detail": "原事项详情",
        })
    result = {
        "text": "风险和事项更新",
        "candidates": [
            {
                "candidate_id": "c_risk_update", "kind": "risk", "operation": "update", "status": "needs_review",
                "data": {"kind": "risk", "id": 201, "desc": "更新后的风险描述", "action": "更新后的措施"},
            },
            {
                "candidate_id": "c_agenda_update", "kind": "agenda", "operation": "update", "status": "accepted",
                "data": {
                    "kind": "agenda", "target_ref": "agenda:301", "title": "更新后的评审事项",
                    "agenda_type": "decide", "detail": "更新后的事项详情",
                },
            },
        ],
        "rejected_candidates": [],
        "relations": [],
    }
    jid = _seed_job(ctx, "job-review-record-kinds", result)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev0 = int(engine.current_revision(conn))

    preview = client.post("/api/v2/ai/material/review-preview", json={"job_id": jid})
    assert preview.status_code == 200, preview.text
    preview_items = {it["candidate_id"]: it for it in preview.json()["data"]["items"]}
    assert preview_items["c_risk_update"]["after"]["desc"] == "更新后的风险描述"
    assert preview_items["c_risk_update"]["can_apply"] is True
    assert preview_items["c_agenda_update"]["after"]["agenda_type"] == "decide"
    assert preview_items["c_agenda_update"]["can_apply"] is True

    r = client.post("/api/v2/ai/material/apply", json={
        "job_id": jid,
        "selected": [{"candidate_id": "c_risk_update"}, {"candidate_id": "c_agenda_update"}],
        "relations": [],
    }, headers={"If-Match": f"rev-{rev0}", "Idempotency-Key": f"mat-record-kinds-{jid}"})
    assert r.status_code == 200, r.text
    assert all(x["status"] == "applied" for x in r.json()["data"]["results"])

    with engine.connection(ctx.db_path, readonly=True) as conn:
        risk = get_record_detail(conn, "risk", 201)
        agenda = get_record_detail(conn, "agenda", 301)
    assert risk["desc"] == "更新后的风险描述" and risk["action"] == "更新后的措施"
    assert agenda["title"] == "更新后的评审事项"
    assert agenda["agenda_type"] == "decide" and agenda["detail"] == "更新后的事项详情"


def test_requirement_update_explicit_empty_target_rejected(client, app, tmp_path):
    ctx = app.state.ctx
    _seed_base(ctx)
    result = {
        "text": "需求更新清空目标",
        "candidates": [
            {
                "candidate_id": "c_req_clear_str", "kind": "requirement", "operation": "update", "status": "accepted",
                "data": {"kind": "requirement", "target_requirement_id": "Q1", "title": "不应写入的新标题"},
            },
            {
                "candidate_id": "c_req_clear_none", "kind": "requirement", "operation": "update", "status": "accepted",
                "data": {"kind": "requirement", "target_requirement_id": "Q1", "title": "不应写入的标题二"},
            },
            {
                "candidate_id": "c_req_clear_alt", "kind": "requirement", "operation": "update", "status": "accepted",
                "data": {"kind": "requirement", "target_requirement_id": "Q1", "title": "不应写入的标题三"},
            },
        ],
        "rejected_candidates": [],
        "relations": [],
    }
    jid = _seed_job(ctx, "job-req-clear-target", result)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        req_before = dict(conn.execute("SELECT title, description FROM requirements WHERE id = 'Q1'").fetchone())
        rev0 = int(engine.current_revision(conn))
        records0 = int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0])
        reqs0 = int(conn.execute("SELECT COUNT(*) FROM requirements").fetchone()[0])

    selected = [
        {"candidate_id": "c_req_clear_str", "overrides": {"target_requirement_id": ""}},
        {"candidate_id": "c_req_clear_none", "overrides": {"target_requirement_id": None}},
        {"candidate_id": "c_req_clear_alt", "overrides": {"requirement_id": None}},
    ]
    preview = client.post("/api/v2/ai/material/review-preview", json={"job_id": jid, "selected": selected})
    assert preview.status_code == 200, preview.text
    items = preview.json()["data"]["items"]
    assert len(items) == 3
    assert all(it["can_apply"] is False and it["issues"] for it in items)
    assert all(it["issues"][0]["field"] == "target_requirement_id" for it in items)

    r = client.post("/api/v2/ai/material/apply", json={"job_id": jid, "selected": selected}, headers={
        "If-Match": f"rev-{rev0}", "Idempotency-Key": f"mat-req-clear-{jid}",
    })
    assert r.status_code == 200, r.text
    results = r.json()["data"]["results"]
    assert len(results) == 3 and all(x["status"] == "failed" for x in results)

    with engine.connection(ctx.db_path, readonly=True) as conn:
        req_after = dict(conn.execute("SELECT title, description FROM requirements WHERE id = 'Q1'").fetchone())
        assert int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]) == records0
        assert int(conn.execute("SELECT COUNT(*) FROM requirements").fetchone()[0]) == reqs0
    assert req_after["title"] == req_before["title"] == "支付需求一"
    assert req_after["description"] == req_before["description"]


def _layer_job(ctx, second=False):
    _seed_base(ctx)
    result = {
        "pipeline_version": "layered", "requested_kinds": ["task", "requirement"], "module_id": 1,
        "text": "支付接口联调改到2027-01-02，支付需求一增加菜单规则",
        "candidates": [
            {"candidate_id": "t", "layer": "primary", "kind": "task", "status": "accepted",
             "title": "支付接口联调", "is_change": True, "field_evidence": {"due_date": ["ev1"]},
             "data": {"kind": "task", "title": "支付接口联调", "due_date": "2027-01-02",
                      "detail": "不应覆盖的材料", "status": "done", "owner": "他人"},
             "evidences": [{"quote": "支付接口联调改到2027-01-02", "evidence_id": "ev1", "start": 0, "end": 18}]},
            {"candidate_id": "q", "layer": "reference", "kind": "requirement", "status": "needs_review",
             "title": "支付需求一", "is_change": True, "data": {"kind": "requirement", "statement": "增加菜单规则"}},
        ],
    }
    result["text_hash"] = sha256_hex(result["text"])
    if second:
        result["candidates"].append(dict(result["candidates"][0], candidate_id="t2"))
    return _seed_job(ctx, result=result)


def test_layered_preview_commit_and_old_client(client, app):
    ctx = app.state.ctx
    jid = _layer_job(ctx)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev, _ = _snapshot(conn)
    headers = {"If-Match": f"rev-{rev}", "Idempotency-Key": "layered-update-one"}
    path = "/api/v2/ai/material/"
    payload = {"job_id": jid, "selected": [{"candidate_id": "t", "overrides": {"selected_fields": ["due_date"]}},
                                           {"candidate_id": "q", "overrides": {"promoted": True, "selected_fields": ["statement"]}}]}
    preview = client.post(path + "review-preview", json=payload).json()["data"]["items"]
    assert all(p["can_apply"] for p in preview), preview
    assert preview[0]["match"]["operation"] == "update"
    assert preview[0]["match"]["target_id"] == 101
    assert preview[0]["after"]["detail"] == "原联调详情"
    assert client.post(path + "apply", json=payload, headers=headers).status_code == 422
    for entry, item in zip(payload["selected"], preview):
        entry["preview_token"] = item["preview_token"]
    res = client.post(path + "apply", json=payload, headers=headers)
    assert res.status_code == 200, res.text
    assert all(item["status"] == "applied" for item in res.json()["data"]["results"]), res.text
    assert client.post(path + "apply", json=payload, headers=headers).json() == res.json()
    with engine.connection(ctx.db_path, readonly=True) as conn:
        d = get_record_detail(conn, "task", 101)
        assert (d["owner"], d["detail"], d["stage_id"], d["due_date"], d["status"]) == (
            "张三", "原联调详情", 1, "2027-01-02", "todo")
        assert conn.execute("SELECT description FROM requirements WHERE id='Q1'").fetchone()[0] == "需求一描述\n\n增加菜单规则"


def test_layered_stale_target_or_reference_blocked(client, app):
    ctx = app.state.ctx
    jid = _layer_job(ctx)
    path = "/api/v2/ai/material/"
    initial = client.post(path + "review-preview", json={"job_id": jid}).json()["data"]["items"]
    assert not any(i["can_apply"] for i in initial)
    entry = {"candidate_id": "t", "overrides": {"operation": "link", "target_id": 101}}
    body = {"job_id": jid, "selected": [entry]}
    preview = client.post(path + "review-preview", json=body).json()["data"]["items"][0]
    assert preview["before"] == preview["after"]
    entry["preview_token"] = preview["preview_token"]
    with ctx.uow() as uow:
        uow.execute("UPDATE records SET owner='新负责人' WHERE id=101 AND kind='task'")
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev, cnt = _snapshot(conn)
    headers = {"If-Match": f"rev-{rev}", "Idempotency-Key": "layered-stale-check"}
    assert client.post(path + "apply", json=body, headers=headers).status_code == 409
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert _snapshot(conn) == (rev, cnt)


def test_layered_source_link_duplicate_target_and_scope(client, app):
    ctx = app.state.ctx
    jid = _layer_job(ctx, second=True)
    path = "/api/v2/ai/material/"
    with ctx.uow() as uow:
        uow.execute("INSERT INTO modules(id, name, order_no) VALUES (2, '其他模块', 2)")
        uow.execute("UPDATE records SET module_id=2,stage_id=NULL WHERE id=102 AND kind='task'")
    with engine.connection(ctx.db_path, readonly=True) as conn:
        before = get_record_detail(conn, "task", 101)
        rev, counts = _snapshot(conn)
    headers = {"If-Match": f"rev-{rev}", "Idempotency-Key": "layered-link"}
    payload = {"job_id": jid, "selected": [
        {"candidate_id": cid, "overrides": {"operation": "link", "target_id": target}}
        for cid, target in [("t", 102), ("t2", 201)]
    ]}
    items = client.post(path + "review-preview", json=payload).json()["data"]["items"]
    assert all(not i["can_apply"] and i["issues"][0]["field"] == "target_id" for i in items)
    for entry in payload["selected"]:
        entry["overrides"]["target_id"] = 101
    items = client.post(path + "review-preview", json=payload).json()["data"]["items"]
    for entry, item in zip(payload["selected"], items, strict=True):
        entry["preview_token"] = item["preview_token"]
    assert client.post(path + "apply", json=payload, headers=headers).status_code == 422
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert _snapshot(conn) == (rev, counts)
    payload["selected"].pop()
    res = client.post(path + "apply", json=payload, headers=headers)
    assert res.status_code == 200 and res.json()["data"]["results"][0]["status"] == "applied", res.text
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert get_record_detail(conn, "task", 101) == before
        assert _snapshot(conn)[1]["ai_material_evidences"] == counts["ai_material_evidences"] + 1
    payload["selected"] = [{"candidate_id": "t2"}]
    repeated = client.post(path + "review-preview", json=payload).json()["data"]["items"][0]
    assert repeated["match"]["operation"] == "duplicate" and not repeated["can_apply"]
