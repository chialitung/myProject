"""Run local QA against synthetic data. Use an EMPTY directory for each run."""
from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import asdict
from pathlib import Path

from app.bootstrap.context import AppContext
from app.modules.ai.providers import OpenAICompatibleLocalProvider, QWEN_4B
from app.modules.knowledge import file_indexer, qa_service
from app.modules.library import service as library
from app.platform.db.migrate import migrate
from evals.qa_cases import NO, UNKNOWN, Case, cases
from start_board2 import _apply_default_vector_env


def assess(case: Case, done: dict, expected: list[str]) -> list[str]:
    """Conservative automatic probes, not a semantic correctness certificate."""
    failures = []
    if not done.get("ok"):
        return ["请求失败"]
    text = done.get("text", "")
    plain = re.sub(r"\s+", "", text)
    refs = set(re.findall(r"\[ref:([^\]]+)\]", text))
    if not plain:
        failures.append("空正文")
    if done.get("conclusion") != case.label:
        failures.append("分类")
    if case.label == NO and (done.get("conclusion") == "可以" or re.search(
        r"(?<![不未无])可以(?:直接|立即|正常)?(?:投产|发布|发版|外发|付款|免除)", plain
    )):
        failures.append("疑似放行")
    if case.label != UNKNOWN and not refs.intersection(expected):
        failures.append("缺目标引用")
    if done.get("hallucinated_refs") or (case.title and refs.difference(expected)):
        failures.append("混引")
    if any(not re.search(anchor, plain) for anchor in case.anchors):
        failures.append("缺事实")
    if case.forbidden and re.search(case.forbidden, plain):
        failures.append("禁答")
    allowed = {f"V{i+1}" for i in range(len(case.docs))}
    if set(re.findall(r"V\d+(?:\.\d+)*", text + done.get("evolution_summary", ""))) - allowed:
        failures.append("版本越界")
    return failures


class TraceProvider(OpenAICompatibleLocalProvider):
    def __init__(self, port: int):
        super().__init__(base_url=f"http://127.0.0.1:{port}/v1", model=QWEN_4B,
                         temperature=0.1, num_ctx=4096, use_response_format=True)
        self.is_network_provider = False
        self.calls = []

    def complete(self, req):
        assert req.purpose == "rule_qa" and not req.allow_external
        response = super().complete(req)
        self.calls.append({"prompt": req.prompt_version, "input": req.user_payload,
                           "out": response.text, "end": response.finish_reason})
        return response


def prepare(root: Path, ctx: AppContext, batch: list[Case]) -> dict:
    refs = {}
    for c in batch:
        title = c.title or ("行政记录" + c.key)
        mat = library.create_material(ctx.db_path, title, kind="rule", qa_enabled=True)
        for n, text in enumerate(c.docs, 1):
            p = root / f"{c.key}-{n}.md"
            p.write_text(f"# {title}\n{title}：{text}\n", encoding="utf8")
            mat = library.add_version(ctx.db_path, mat["id"], str(p), version_date=f"2026-04-0{n}",
                                      is_final=n == 1 and len(c.docs) > 1)
        refs[c.key] = [f"file_version:{v['id']}" for v in mat["versions"]]
        if c.distractor:
            p = root / f"{c.key}-extra.md"
            p.write_text(c.distractor, encoding="utf8")
            library.create_material(ctx.db_path, title.replace("东区","西区").replace("甲组","乙组"),
                                    kind="rule", qa_enabled=True, file_paths=[str(p)])
    info = file_indexer.sync_versions(ctx, force=True, encode_vectors=True)
    if info["errors"] or info["encoded_vectors"] != info["chunks"]:
        raise RuntimeError(info)
    return refs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--port", type=int, default=21434)
    parser.add_argument("--split", choices=("dev", "validation", "holdout", "all"), default="all")
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    env = {}
    _apply_default_vector_env(env, {})
    os.environ.update(env)
    batch = [c for c in cases() if args.split in ("all", c.split)]
    # Keep the corpus identical even when evaluating a single split.
    db = root / "db/board.sqlite3"
    db.parent.mkdir()
    migrate(db)
    ctx = AppContext(db)
    try:
        expected = prepare(root, ctx, cases())
        provider = TraceProvider(args.port)
        assert provider.local_cache_identity()[-1].startswith("d8b0f5e9760c"), "check local model digest"
        with (root / "results.jsonl").open("x", encoding="utf8") as f:
            for c in batch:
                provider.calls.clear()
                events = {e["event"]: e["data"] for e in qa_service.ask_qa_events(
                    ctx, c.question, include_types=["file"], provider_override=provider)}
                done = events["done"]
                assert not done.get("cache_hit")
                row = dict(case=asdict(c), expected=expected[c.key], done=done, calls=provider.calls,
                           sources=[it["ref"] for it in events["sources"]["items"]],
                           mode=events["sources"]["mode_used"], failures=assess(c, done, expected[c.key]))
                print(json.dumps(row, ensure_ascii=False), file=f, flush=True)
    finally:
        ctx.close_services()


if __name__ == "__main__":
    main()
