"""Separated dataset preparation, isolated application runs and offline scoring."""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace


def run(inputs, work):
    from app.modules.knowledge import entity_sync, file_indexer, qa_service
    from app.modules.library import service as library
    from app.platform.db import engine
    from app.platform.db.migrate import migrate

    cases = json.loads(inputs.read_text(encoding="utf8"))
    work.mkdir(parents=True, exist_ok=False)
    db = work / "db/board.sqlite3"
    db.parent.mkdir()
    migrate(db)
    ctx = SimpleNamespace(db_path=db, _vector_client=None)
    roots = {}
    with engine.connection(db) as conn:
        for n, (key, case) in enumerate(cases.items(), 1):
            if "edges" not in case:
                continue
            base = n * 100
            roots[key] = base
            for i in range(case["size"]):
                conn.execute("INSERT INTO records (id,kind,title,status) VALUES (?,'task',?,?)",
                             (base+i, f"模拟工作{base+i}", "done" if i % 3 == 0 else "doing"))
                conn.execute("INSERT INTO task_details(record_id) VALUES (?)", (base+i,))
            for a, b, kind in case["edges"]:
                conn.execute("INSERT INTO record_links(src_kind,src_id,dst_kind,dst_id,type,created_at) "
                             "VALUES ('task',?,'task',?,?,'2026-01-01')", (base+a, base+b, kind))
        conn.commit()
    entity_sync.sync_all_entities(ctx, encode_vectors=False)
    versions = {}
    for key, case in cases.items():
        if "tags" not in case:
            continue
        mat = library.create_material(db, f"样本{key}", kind="rule", qa_enabled=True)
        roots[key] = mat["id"]
        versions[key] = []
        for seq, tags in enumerate(case["tags"], 1):
            p = work / f"{key}-{seq}.md"
            p.write_text(f"这是{key}的第{seq}版。", encoding="utf8")
            rewritten = []
            for tag in tags:
                if tag.startswith("替代版本ID="):
                    local = int(tag.split("=")[1])
                    # Self reference is invalid. The test creates versions sequentially.
                    target = versions[key][local-1] if local < seq else -1
                    tag = "替代版本ID=" + str(target)
                rewritten.append(tag)
            mat = library.add_version(db, mat["id"], str(p), tags=rewritten,
                                      version_date="2025-01-01", is_final=seq == 1)
            vid = max(v["id"] for v in mat["versions"])
            versions[key].append(vid)
            if f"替代版本ID={seq}" in tags:
                library.update_version(db, vid, {"tags": [t.replace("ID=-1", "ID="+str(vid)) for t in rewritten]})
    file_indexer.sync_versions(ctx, encode_vectors=False)
    results = {}
    for key, case in cases.items():
        modes = ("upstream", "downstream") if "edges" in case else ("versions",)*4
        answers = []
        for i, mode in enumerate(modes, 1):
            base = roots[key]
            options = {"knowledge_mode": mode}
            if mode == "versions":
                options.update(object_ref=f"material:{base}", as_of=f"2026-0{i}-01")
            else:
                options.update(object_ref=f"task:{base + case['root']}", depth=case["depth"])
            events = list(qa_service.ask_qa_events(ctx, "结构化查询", context=options))
            done = events[-1]["data"]
            if not done.get("knowledge") or done.get("answer_mode") != "structured":
                raise RuntimeError((key, done))
            graph = done["knowledge"]
            answers.append(dict(mode=mode, graph=graph, answer=done["text"], refs=done["refs"]))
        results[key] = dict(base=base, versions=versions.get(key), answers=answers)
    (work / "results.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf8")


def score(folder, work):
    inputs, expected, results = [json.loads(f.read_text(encoding="utf8")) for f in
                                (folder/"inputs.json", folder/"expected.json", work/"results.json")]
    if not inputs or inputs.keys() != expected.keys() or inputs.keys() != results.keys():
        raise ValueError("Missing or extra cases")
    grades = []
    for key, case in inputs.items():
        data = results[key]
        truth = expected[key]
        if len(data["answers"]) != len(truth):
            raise ValueError("Incomplete run")
        for i, result in enumerate(data["answers"]):
            g = result["graph"]
            if "edges" in case:
                mode = ("upstream", "downstream")[i]
                allowed = {(a, b) if not i else (b, a) for a, b, t in case["edges"] if t == "depends"}
                def local(ref):
                    return int(ref.split(":")[1])-data["base"]
                actual = {str(local(n["ref"])): n["distance"] for n in g["nodes"][1:]}
                ok = (actual == truth[mode] and len(actual)+1 == len(g["nodes"])
                      and local(g["root"]) == case["root"] and g["mode"] == mode)
                for n in g["nodes"]:
                    path = [local(r) for r in n["path"]]
                    ok &= (path[0] == case["root"] and path[-1] == local(n["ref"])
                           and len(path)-1 == n["distance"] and all(pair in allowed for pair in zip(path, path[1:]))
                           and n["ref"] in result["refs"] and f"[ref:{n['ref']}]" in result["answer"])
                ok &= all(e["type"] == "depends" for e in g["edges"])
                reached = {case["root"], *(int(k) for k in truth[mode])}
                ok &= g["truncated"] == any(a in reached and b not in reached for a, b in allowed)
            else:
                row = g["timeline"]
                ref = row["effective_ref"]
                target = truth[i]
                want = f"file_version:{data['versions'][target-1]}" if isinstance(target, int) else None
                state = "active" if want else (target or "none")
                ok = row["state"] == state and ref == want and (not want or f"[ref:{want}]" in result["answer"])
            grades.append(dict(key=key, query=i+1, passed=ok))
    (work/"scores.json").write_text(json.dumps(grades, indent=2), encoding="utf8")
    for prefix in ("G", "V"):
        batch = [r for r in grades if r["key"].startswith(prefix)]
        print(prefix, sum(r["passed"] for r in batch), "/", len(batch))
    if not all(row["passed"] for row in grades):
        raise SystemExit(1)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["freeze", "run", "score"])
    p.add_argument("dataset", type=Path)
    p.add_argument("--work", type=Path)
    p.add_argument("--seed", type=int, default=20261228)
    args = p.parse_args()
    if args.action == "freeze":
        from evals.knowledge_reference import freeze
        freeze(args.dataset, args.seed)
    elif args.work is None:
        p.error("--work is required for run and score")
    elif args.action == "run":
        run(args.dataset/"inputs.json", args.work.resolve())
    else:
        score(args.dataset, args.work)
