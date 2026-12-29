"""Run a frozen set of new, synthetic QA tasks on loopback only."""
import csv
import json
import os
import sys
from pathlib import Path

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway
from app.modules.knowledge import qa_service
from app.platform.db.migrate import migrate
from evals.qa_cases import Case
from evals.qa_quality import TraceProvider, prepare
from start_board2 import _apply_default_vector_env


def expand(body: str) -> str:
    padding = "".join(
        f"\n\n## 归档附录第{i}节\n资料归档采用双面纸张，目录与扫描件分开放置。"
        "纸质清单由档案室保存，分类标签按季度更换。旧版装订封面统一回收。"
        for i in range(1, 55))
    return body.replace("@@", padding + "\n\n## 业务说明\n")


def main(root: Path, group: str, repeats: int):
    if group not in ("A", "B", "C", "D") or repeats < 1:
        raise ValueError("Expected A, B, C or D and a positive repeat count")
    with Path(__file__).with_suffix(".tsv").open(encoding="utf8") as f:
        rows = [r for r in csv.DictReader(f, delimiter="\t") if r["组"] == group]
    docs = []
    for i, row in enumerate(rows, 1):
        for prefix in ("", "补充"):
            if row[prefix + "标题"]:
                docs.append(Case(f"{group}{i}{prefix}", group, "", row[prefix + "标题"],
                                 "", (expand(row[prefix + "正文"]),), "", ()))
    root.mkdir(parents=True, exist_ok=False)
    env = {}
    _apply_default_vector_env(env, {})
    os.environ.update(env)
    db = root / "db/board.sqlite3"
    db.parent.mkdir()
    migrate(db)
    ctx = AppContext(db)
    try:
        refs = prepare(root, ctx, docs)
        provider = TraceProvider(11434)
        assert provider.local_cache_identity()[-1].startswith("d8b0f5e9760c")
        from unittest.mock import patch
        with patch.object(AiGateway, "_cache_get", return_value=None), (root / "answers.jsonl").open("x") as f:
            for rep in range(1, repeats + 1):
                for i, row in enumerate(rows, 1):
                    provider.calls.clear()
                    key = f"{group}{i}"
                    events = {e["event"]: e["data"] for e in qa_service.ask_qa_events(
                        ctx, row["问题"], include_types=["file"], provider_override=provider)}
                    done = events["done"]
                    assert not done.get("cache_hit") and done["ok"], done
                    data = dict(rep=rep, key=key, gold=refs[key]+refs.get(key+"补充", []),
                                done=done, calls=provider.calls, sources=[it["ref"] for it in events["sources"]["items"]])
                    print(json.dumps(data, ensure_ascii=False), file=f, flush=True)
    finally:
        ctx.close_services()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), sys.argv[2], int(sys.argv[3]))
