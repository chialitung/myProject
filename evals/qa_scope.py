"""Synthetic contextual QA. All titles, numbers and module links are fictional."""
import csv
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway
from app.modules.knowledge import file_indexer, qa_service
from app.modules.library import service as library
from app.platform.db import engine
from app.platform.db.migrate import migrate
from evals.qa_quality import TraceProvider
from start_board2 import _apply_default_vector_env


def prepare(ctx, root, rows):
    with engine.connection(ctx.db_path) as db:
        db.executemany("INSERT INTO modules (id, name) VALUES (?, ?)",
                       enumerate(["迎春", "金秋", "枫叶", "杉木", "云杉"], 1))
        db.commit()
    for i, row in enumerate(rows, 1):
        for j, doc in enumerate(row["材料"].split("|"), 1):
            if doc == "-":
                continue
            name, body = doc.split("=")
            title, _, mid = name.partition("@")
            mat = library.create_material(ctx.db_path, title, kind="rule", qa_enabled=True)
            if mid:
                library.add_link(ctx.db_path, mat["id"], "module", mid)
            versions = body.split("~")
            for v, text in enumerate(versions, 1):
                p = root / f"{i}-{j}-{v}.md"
                p.write_text(f"# {title}\n{title}：{text}\n", encoding="utf8")
                library.add_version(ctx.db_path, mat["id"], str(p), version_date=f"2026-04-0{v}",
                                    is_final=v == 1 and len(versions) > 1)
    info = file_indexer.sync_versions(ctx, force=True, encode_vectors=True)
    assert not info["errors"] and info["encoded_vectors"] == info["chunks"], info


def main(root, group):
    if group not in {"A", "B", "C", "D"}:
        raise ValueError(group)
    with Path(__file__).with_suffix(".tsv").open(encoding="utf8") as f:
        rows = [r for r in csv.DictReader(f, delimiter="\t") if r["组"] == group]
    root.mkdir(parents=True, exist_ok=False)
    env = {}
    _apply_default_vector_env(env, {})
    os.environ.update(env)
    db = root / "db/board.sqlite3"
    db.parent.mkdir()
    migrate(db)
    ctx = AppContext(db)
    try:
        prepare(ctx, root, rows)
        provider = TraceProvider(11434)
        assert provider.local_cache_identity()[-1].startswith("d8b0f5e9760c")
        with patch.object(AiGateway, "_cache_get", return_value=None), (root/"answers.jsonl").open("x") as out:
            for i, r in enumerate(rows, 1):
                provider.calls.clear()
                context = {"module_id": int(r["上下文"])} if r["上下文"] else None
                events = {e["event"]: e["data"] for e in qa_service.ask_qa_events(
                    ctx, r["问题"], context=context, include_types=["file"], provider_override=provider)}
                done = events["done"]
                assert done["ok"] and not done.get("cache_hit"), done
                x = dict(key=f"{group}{i}", done=done, calls=provider.calls, sources=events["sources"]["items"])
                print(json.dumps(x, ensure_ascii=False), file=out, flush=True)
    finally:
        ctx.close_services()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), sys.argv[2])
