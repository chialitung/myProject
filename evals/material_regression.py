"""Offline material diagnostics. No model, database, label or service writes."""

import argparse
import json
from pathlib import Path

from app.modules.ai.material_claims import verified_claims
from evals.live_material import gold_content_sha256, match_candidates, pair_match_quality

ROOT = Path(__file__).resolve().parents[1]


def transcript_path(name):
    base = Path(name).name
    for candidate in (ROOT / "docs" / "ai_test" / base, ROOT / "docs" / base):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"找不到材料原文: {base}")


def scores(cards, gold):
    pairs = match_candidates(cards, gold)["matched_pairs"]
    edges = [
        (i, j)
        for i, c in enumerate(cards)
        for j, g in enumerate(gold)
        if pair_match_quality(c, g) is not None
    ]
    pc = {i for i, j in edges}
    gc = {j for i, j in edges}
    tp = len(pairs)

    def rates(left, right):
        p = left / len(cards) if cards else None
        r = right / len(gold) if gold else None
        f = (2 * p * r / (p + r) if p and r else 0.0) if gold else None
        return dict(precision=p, recall=r, f1=f)

    return dict(
        cards=len(cards),
        gold=len(gold),
        hits=tp,
        strict=rates(tp, tp),
        grouped=rates(len(pc), len(gc)),
        matched_cards=len(pc),
        covered_labels=len(gc),
        pressure=[gold[j]["id"] for j in sorted(gc - {b for _, b in pairs})],
    )


def inspect_gold(text, items):
    rows = []
    for i, g in enumerate(items):
        flags = []
        a, b = g["start"], g["end"]
        q = g["evidence_quote"]
        if not 0 <= a < b <= len(text) or text[a:b] != q:
            flags.append("区间原话不一致")
        if len(q.strip()) < 12 or text.count(q) > 1:
            flags.append("短句或重复引文")
        if any(
            k in g["title"] and k.lower() not in q.lower() for k in ("HRBP", "PDD", "XCO", "CEO", "GCB")
        ):
            flags.append("角色或缩写需上下文")
        for j, y in enumerate(items):
            if i == j:
                continue
            if pair_match_quality(g, y) is not None:
                flags.append("同类配对重叠 " + y["id"])
        rows.append(dict(id=g["id"], title=g["title"], flags=flags))
    return rows


def diagnose(text, report, gold):
    cards = [c for c in report["candidates"] if c.get("layer", "primary") == "primary"]
    kept = [c for c in cards if verified_claims(text, c)]
    return dict(
        before=scores(cards, gold),
        after=scores(kept, gold),
        invalid=len(cards) - len(kept),
        review=inspect_gold(text, gold),
    )


def matrix(directories):
    result = {}
    for label in sorted((ROOT / "evals/material_gold").glob("*.json")):
        g = json.loads(label.read_text())
        text = transcript_path(g["document"]).read_text(encoding="utf-8")
        files = [d / label.name for d in directories if (d / label.name).is_file()]
        if not files:
            raise ValueError(f"missing report: {label.name}")
        r = json.loads(files[0].read_text())
        if r.get("status") != "succeeded" or Path(r["document"]).name != Path(g["document"]).name:
            raise ValueError(f"wrong document or incomplete run: {label.name}")
        result[label.stem] = dict(
            source=str(files[0]), gold_hash=gold_content_sha256(g), **diagnose(text, r, g["items"])
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directories", nargs="+", type=Path, help="documents directories, first match wins"
    )
    print(json.dumps(matrix(parser.parse_args().directories), ensure_ascii=False, indent=2))
