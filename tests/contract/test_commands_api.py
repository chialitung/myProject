from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(tmp_path: Path):
    app = create_app(tmp_path / "board.sqlite3", start_background=False, enable_jobs=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def hdrs(client):
    data = client.get("/api/v2/session").json()["data"]
    return {"X-CSRF-Token": data["csrf_token"], "X-Requested-With": "XMLHttpRequest"}


def _post(client, url, body, hdrs, rev=None, idem="cmd-test-1"):
    h = {**hdrs, "Idempotency-Key": idem}
    if rev is not None:
        h["If-Match"] = f'"rev-{rev}"'
    return client.post(url, json=body, headers=h)


def test_batch_commands_atomic_and_temp_ids(client, hdrs):
    rev = client.get("/api/v2/bootstrap").json()["revision"]
    batch = {
        "ops": [
            {"op": "create", "type": "module", "data": {"name": "批模块"}, "temp_id": "$m"},
            {
                "op": "create", "type": "stage",
                "data": {
                    "module_id": "$m", "stage_key": "dev", "name": "批阶段",
                    "plan_start": "2026-12-01", "plan_end": "2026-12-20",
                },
                "temp_id": "$s",
            },
            {
                "op": "create", "type": "task",
                "data": {
                    "title": "批任务", "module_id": "$m", "stage_id": "$s",
                    "owner": "甲", "detail": "正文", "due_date": "2026-12-18",
                },
                "temp_id": "$t",
            },
            {"op": "create", "type": "task", "data": {"title": "依赖它的任务", "module_id": "$m", "stage_id": "$s", "owner": "乙", "detail": "d", "due_date": "2026-12-20"}},
        ]
    }
    r = _post(client, "/api/v2/commands", batch, hdrs, rev=rev, idem="batch-1")
    assert r.status_code == 200, r.text
    body = r.json()
    mid = body["data"]["aliases"]["$m"]
    sid = body["data"]["aliases"]["$s"]
    tid = body["data"]["aliases"]["$t"]
    assert mid > 0 and sid > 0 and tid > 0
    new_rev = body["revision"]
    assert new_rev == rev + 1

    # Replay with same Idempotency-Key returns identical body and does not bump revision
    replay = _post(client, "/api/v2/commands", batch, hdrs, rev=rev, idem="batch-1")
    assert replay.status_code == 200
    assert replay.json() == body
    assert client.get("/api/v2/bootstrap").json()["revision"] == new_rev

    # Invalid op in the middle rolls back everything atomically
    bad_batch = {
        "ops": [
            {"op": "create", "type": "module", "data": {"name": "不应留下"}},
            {"op": "create", "type": "task", "data": {"title": "坏任务缺阶段", "status": "todo"}},
        ]
    }
    bad = _post(client, "/api/v2/commands", bad_batch, hdrs, rev=new_rev, idem="batch-bad")
    assert bad.status_code == 422, bad.text
    assert client.get("/api/v2/bootstrap").json()["revision"] == new_rev
    assert "不应留下" not in str(client.get("/api/v2/modules").json())

    # Module deletion requires full name confirmation via acknowledgements
    unconfirmed = _post(
        client, "/api/v2/commands",
        {"ops": [{"op": "delete", "type": "module", "id": mid}]}, hdrs,
        rev=new_rev, idem="del-nope",
    )
    assert unconfirmed.status_code == 409, unconfirmed.text
    confirmed = _post(
        client, "/api/v2/commands",
        {
            "ops": [{"op": "delete", "type": "module", "id": mid}],
            "acknowledgements": [{"type": "module", "id": mid, "name": "批模块"}],
        },
        hdrs, rev=new_rev, idem="del-yes",
    )
    assert confirmed.status_code == 200, confirmed.text
    assert client.get(f"/api/v2/records/task/{tid}").status_code == 404


def test_if_match_required(client, hdrs):
    r = _post(client, "/api/v2/commands", {"ops": [{"op": "create", "type": "module", "data": {"name": "m"}}]}, hdrs, rev=None)
    assert r.status_code == 428
    r2 = _post(client, "/api/v2/commands", {"ops": [{"op": "create", "type": "module", "data": {"name": "m"}}]}, hdrs, rev=999)
    assert r2.status_code == 412
