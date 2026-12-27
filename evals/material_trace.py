"""Read-only row-level material comparison. Uses frozen V11 matching without changing labels."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from evals.live_material import match_candidates, overlap_ratio, pair_match_quality, prf_by_kind

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def trace(report, gold):
    cards = report["candidates"]
    main = [c for c in cards if c.get("layer", "primary") == "primary"]
    other = [c for c in cards if c.get("layer") == "reference"] + report.get("rejected_candidates", [])
    analysis = report.get("analysis") or {}
    facts = analysis.get("facts", [])
    topics = {fid: t for t in analysis.get("topics", []) for fid in t["fact_ids"]}
    result = match_candidates(main, gold)
    pairs = {j: i for i, j in result["matched_pairs"]}
    hits = []
    for j, g in enumerate(gold):
        nearby = sorted(
            [f for f in facts if overlap_ratio(f["evidence"], g) > 0],
            key=lambda f: -overlap_ratio(f["evidence"], g),
        )
        if j in pairs:
            why, chosen = "命中", main[pairs[j]]
        else:

            def find(pool, same_kind):
                return next(
                    (
                        c
                        for c in pool
                        if pair_match_quality(c, g if same_kind else dict(g, kind=c["kind"]))
                    ),
                    None,
                )

            if chosen := find(main, True):
                why = "一对一挤压"
            elif chosen := find(other, True):
                why = "隔离" if chosen.get("layer") == "isolated" else "备查"
            elif chosen := find(main, False):
                why = "主单异类"
            elif chosen := find(other, False):
                why = "非主单异类"
            elif not nearby:
                why = "无交集" if facts else "未配对"
            elif any(topics.get(f["id"], {}).get("candidate_id") for f in nearby):
                why = "证据边界"
            else:
                why = "仅分析"
        subject = topics.get(nearby[0]["id"], {}) if nearby else {}
        hits.append(
            dict(
                id=g["id"],
                why=why,
                index=pairs.get(j, -1) + 1,
                title=chosen["title"] if chosen else subject.get("title", ""),
                kind=chosen["kind"] if chosen else "",
                reason=(chosen.get("layer_reason") if chosen else subject.get("reason")) or "",
                candidate_id=chosen["candidate_id"] if chosen else None,
            )
        )
    extras = []
    for i in result["unmatched_prediction_indices"]:
        c = main[i]
        shared = [g["id"] for g in gold if pair_match_quality(c, dict(g, kind=c["kind"]))]
        extras.append(
            dict(
                number=i + 1,
                title=c["title"],
                kind=c["kind"],
                shared=shared,
                reason=c.get("layer_reason"),
                offset=c.get("evidence_start"),
                id=c["candidate_id"],
            )
        )
    return dict(
        overall=prf_by_kind(main, gold, result)["overall"],
        causes=Counter(r["why"] for r in hits),
        hits=hits,
        extras=extras,
    )


def compare(base, code):
    (old,) = (ROOT / ".artifacts/layered-v12" / f"round4-{code}" / "documents").glob("*.json")
    paths = [
        ROOT / ".artifacts/live-material" / f"v11-fixed-r{i}" / "documents" / old.name for i in (1, 2)
    ]
    paths.extend(
        [
            old,
            base / f"new-{code}" / "documents" / old.name,
            base / f"checked-{code}" / "documents" / old.name,
            base / f"result-{code}" / "documents" / old.name,
        ]
    )
    labels = load(ROOT / "evals/material_gold" / old.name)["items"]
    docs = [load(p) for p in paths]
    if any(
        d["document"] != docs[0]["document"] or d["gold_sha256"] != docs[0]["gold_sha256"] for d in docs
    ):
        raise ValueError("材料、参考标注或历史结果不一致")
    unfiltered = dict(
        docs[-2],
        candidates=[
            dict(c, layer="primary") if c.get("demotion") else c for c in docs[-2]["candidates"]
        ],
    )
    return dict(
        labels=labels, versions=[trace(d, labels) for d in docs], before_filter=trace(unfiltered, labels)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    base = parser.parse_args().base
    for code in ("OPR", "PEL"):
        data = compare(base, code)
        for v in data["versions"]:
            print(code, v["overall"], v["causes"])
        (base / f"{code}-trace.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
