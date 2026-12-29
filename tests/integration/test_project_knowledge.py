from datetime import date
from types import SimpleNamespace

import pytest

from app.errors import AppError
from app.modules.knowledge import entity_sync, file_indexer, qa_service
from app.modules.knowledge.effectivity import timeline
from app.modules.knowledge.project_graph import knowledge
from app.modules.library import service as library
from app.platform.db import engine


@pytest.fixture
def graph_db(db_path):
    ctx = SimpleNamespace(db_path=db_path, _vector_client=None)
    with engine.connection(db_path) as conn:
        conn.execute("INSERT INTO modules(id,name) VALUES (1,'仓储'),(2,'运输')")
        conn.execute("INSERT INTO stages(id,module_id,stage_key,name) VALUES (1,1,'dev','一期')")
        conn.executemany("INSERT INTO records(id,kind,title,status,module_id,stage_id,owner) VALUES (?,?,?,?,?,?,?)", [
            (1,'task','出仓', 'todo',1,1,'刘云'), (2,'task','核验','doing',1,1,'陈工'),
            (3,'risk','单据遗失','resolved',1,None,'周勇'), (4,'task','核验','done',2,None,'李工')])
        conn.execute("INSERT INTO task_details(record_id) VALUES (1),(2),(4)")
        conn.execute("INSERT INTO risk_details(record_id) VALUES (3)")
        conn.executemany("INSERT INTO record_links(src_kind,src_id,dst_kind,dst_id,type,created_at) "
                         "VALUES ('task',?,?,?,?, '2026-01-01')",
                         [(1,'task',2,'depends'), (2,'risk',3,'depends'), (1,'task',4,'next'),
                          (1,'risk',3,'related'), (4,'task',1,'depends')])
        conn.execute("INSERT INTO requirements(id,title,requester,description,status,proposed_at,updated_at,module_id) "
                     "VALUES ('r1','出仓流程','甲','说明','review','2026-01-01','2026-01-01',1),"
                     "('r2','核验流程','乙','说明','review','2026-01-01','2026-01-01',1)")
        conn.execute("INSERT INTO requirement_links VALUES ('r1','r2','depends')")
        conn.execute("INSERT INTO requirement_record_links(id,requirement_id,target_kind,target_id,type,created_at) "
                     "VALUES ('z','r1','task','1','realizes','2026-01-01')")
        conn.commit()
    entity_sync.sync_all_entities(ctx, encode_vectors=False)
    return ctx


def test_graph_snapshot_scope_directions_and_limits(graph_db):
    db = graph_db.db_path
    with engine.connection(db, readonly=True) as conn:
        rev = engine.current_revision(conn)
    g = knowledge(db, "task:1", "upstream", depth=3)
    assert [n["ref"] for n in g["nodes"]] == ["task:1", "task:2", "risk:3"]
    assert g["nodes"][2]["path"] == ["task:1", "task:2", "risk:3"]
    assert [e["prerequisite_closed"] for e in g["edges"]] == [False, True]
    assert not g["truncated"]
    assert knowledge(db, "task:1", "upstream")["truncated"]
    assert knowledge(db, "task:1", "upstream", depth=3, limit=2)["truncated"]
    assert knowledge(db, "task:1", "downstream")["nodes"][1]["ref"] == "task:4"
    narrow = knowledge(db, "task:1", "upstream", depth=3, include_types=["task"])
    assert "单据遗失" not in str(narrow)
    assert knowledge(db, "requirement:r1", "upstream")["nodes"][1]["ref"] == "requirement:r2"
    assert {e["type"] for e in knowledge(db, "task:1", "relations")["edges"]} >= {
        "next", "depends", "related", "realizes", "belongs_to"}
    assert knowledge(db, "task:1")["revision"] == rev


def test_ask_exact_ambiguity_and_explicit_scope(graph_db):
    def ask(q, **kw):
        rows = list(qa_service.ask_qa_events(graph_db, q, **kw))
        assert [x["event"] for x in rows] == ["sources", "evolution", "done"]
        return rows[-1]["data"]
    assert "无法唯一定位" in ask("核验的基本信息")["text"]
    assert "陈工" in ask("《核验》的基本信息", context={"module_id":1})["text"]
    done = ask("出仓的前置依赖有哪些？", context={"depth":2})
    assert done["refs"] == ["task:1", "task:2", "risk:3"]
    assert done["answer_mode"] == "structured"
    assert "出仓 依赖 核验 依赖 单据遗失" in done["text"]
    hidden = ask("查对象", context={"knowledge_mode":"object","object_ref":"risk:3"},include_types=["task"])
    assert not hidden["knowledge"] and "单据遗失" not in str(hidden)


def test_revision_metadata_and_pinned_link(graph_db, tmp_path):
    db = graph_db.db_path
    mat = library.create_material(db, "出仓规程", kind="rule")
    mid = mat["id"]
    ids = []
    for i in range(3):
        path = tmp_path/f"v{i}.md"
        path.write_text(f"实际正文{i}。")
        tags = [["生效日=2025-02-01"], ["生效日=2026-01-01", f"替代版本ID={ids[0] if ids else 0}"], ["效力=草案"]][i]
        mat = library.add_version(db, mid, str(path), tags=tags, is_final=i == 0)
        ids.append(max(x["id"] for x in mat["versions"]))
    library.add_link(db, mid, "task", 1, version_mode="pinned", pinned_version_id=ids[0])
    library.add_link(db, mid, "task", 2, version_mode="final")
    library.add_link(db, mid, "task", 4)
    file_indexer.sync_versions(graph_db, encode_vectors=False)
    ref = f"material:{mid}"
    links = knowledge(db, ref, "relations")["edges"]
    assert {x["version_mode"]:x["version_ref"] for x in links if x["type"]=="references"} == {
        "pinned":f"file_version:{ids[0]}", "final":f"file_version:{ids[0]}", "latest":f"file_version:{ids[2]}"}
    linked = list(qa_service.ask_qa_events(graph_db, "查关联", context={
        "knowledge_mode": "relations", "object_ref": "task:1"}))[-1]["data"]
    assert f"file_version:{ids[0]}" in linked["refs"] and f"file_version:{ids[2]}" not in linked["refs"]
    result = knowledge(db, ref, "versions", as_of="2026-02-01")["timeline"]
    assert result["effective_ref"] == f"file_version:{ids[1]}"
    ev = list(qa_service.ask_qa_events(graph_db, "《出仓规程》的生效版本", context={"as_of":"2025-12-31"}))
    assert ev[-1]["data"]["current_basis_ref"] == f"file_version:{ids[0]}"
    with engine.connection(db) as conn:
        conn.execute("UPDATE material_item SET version_policy='final' WHERE id=?", (mid,))
        conn.commit()
    assert knowledge(db,ref,"versions")["timeline"]["state"] == "unknown"
    assert not any(e.get("version_mode")=="latest" for e in knowledge(db,ref,"relations")["edges"])


@pytest.mark.parametrize("kwargs",[{"depth":0},{"depth":7},{"limit":101},{"mode":"update"},{"as_of":"invalid"}])
def test_invalid_arguments(graph_db, kwargs):
    with pytest.raises(AppError):
        knowledge(graph_db.db_path, "task:1", **kwargs)


def test_final_and_recorded_dates_are_not_effectivity():
    result = timeline([dict(id=5, seq=1, final=True, recorded="1999-01-01", tags=[])], date.today())
    assert result["state"] == "unknown" and result["effective_ref"] is None


def test_read_api(graph_db, client):
    r = client.get("/api/v2/qa/knowledge", params={"ref":"task:1","mode":"upstream"})
    assert r.status_code == 200
    assert r.json()["data"]["nodes"][0]["owner"] == "刘云"
    assert client.get("/api/v2/qa/knowledge?ref=task:999").status_code == 404
    assert client.get("/api/v2/qa/knowledge?ref=task:1&depth=-1").status_code == 422


def test_as_of_limits_model_to_one_version_and_abstains_on_conflict(graph_db, tmp_path):
    from app.modules.ai.providers import FakeProvider

    db = graph_db.db_path
    mat = library.create_material(db, "搬运细则", kind="rule")
    files = []
    for i, tags in enumerate([["生效日=2026-01-01"], ["效力=草案"]]):
        path = tmp_path / f"搬运-{i}.md"
        path.write_text(f"运费为{15 + i}元。", encoding="utf8")
        mat = library.add_version(db, mat["id"], str(path), tags=tags)
        files.append(max(v["id"] for v in mat["versions"]))
    file_indexer.sync_versions(graph_db, encode_vectors=False)
    expected = f"file_version:{files[0]}"
    provider = FakeProvider(default={"answer": f"15元 [ref:{expected}]", "conclusion": "情况说明",
                                     "current_basis_ref":expected, "evolution_summary":""})
    def query():
        return list(qa_service.ask_qa_events(graph_db, "搬运细则的运费是多少？",
                     context={"as_of":"2026-06-01"}, include_types=["file"], provider_override=provider))
    events = query()
    payload = provider.calls[0].user_payload
    assert payload["allowed_refs"] == [expected]
    assert "15元" in payload["evidence"] and "16元" not in payload["evidence"]
    assert events[-1]["data"]["effectivity"]["effective_ref"] == expected
    library.update_version(db, files[1], {"tags":["生效日=2026-02-01"]})
    done = query()[-1]["data"]
    assert done["conclusion"] == "未找到明确依据" and done["effectivity"]["state"] == "conflict"
    assert len(provider.calls) == 1
