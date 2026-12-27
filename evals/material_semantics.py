"""Offline, evidence-bound semantic adjudication. No model, network, or board access."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

STATES = ("covered", "partial", "misread", "missing")


def main_cards(report):
    return [c for c in report["candidates"] if c.get("layer", "primary") == "primary"]


def fingerprint(cards):
    # Bind judgments to these exact titles, fields, source positions and order.
    return hashlib.sha256(json.dumps(cards, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def assess(report, cases, audit):
    """One verdict per business check. Never infer correctness from proximity or card count."""
    cards = main_cards(report)
    lookup = {c["candidate_id"]: c for c in cards}
    if (
        not cases
        or len(lookup) != len(cards)
        or audit["fingerprint"] != fingerprint(cards)
        or audit["document"] != report["document"]
        or audit["gold_sha256"] != report["gold_sha256"]
    ):
        raise ValueError("清单、材料或标注与复核记录不一致")
    judgments = audit["judgments"]
    if set(cases) != set(judgments):
        raise ValueError("核查点缺失或有未登记项")
    counts = Counter()
    contributing = set()
    for key, row in judgments.items():
        ids, verdict = row["cards"], row["verdict"]
        if (
            verdict not in STATES
            or not isinstance(ids, list)
            or not all(isinstance(i, str) and i in lookup for i in ids)
            or len(ids) != len(set(ids))
            or bool(ids) != (verdict != "missing")
            or row["criterion"] != cases[key]
            or not str(row.get("reason") or "").strip()
        ):
            raise ValueError(f"无效语义裁决 {key}")
        for cid in ids:
            c = lookup[cid]
            if not (c.get("evidence_quote") or any(e.get("quote") for e in c.get("evidences", []))):
                raise ValueError(f"缺少原文证据 {key}")
        counts[verdict] += 1
        if verdict == "covered":
            contributing.update(ids)
    duplicates = audit.get("duplicates", {})
    for cid, target in duplicates.items():
        if cid not in lookup or target not in lookup or target in duplicates:
            raise ValueError("重复项必须指向保留卡，禁止环或链")
    return dict(
        **{k: counts[k] for k in STATES},
        cases=len(cases),
        cards=len(cards),
        coverage=round(counts["covered"] / len(cases), 4),
        supporting_cards=len(contributing),
        confirmed_duplicates=len(duplicates) if "duplicates" in audit else None,
    )


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("report", "cases", "audit"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            assess(
                *(
                    json.loads(p.read_text(encoding="utf-8"))
                    for p in (args.report, args.cases, args.audit)
                )
            ),
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()


def duplicate_candidates(cards):
    """Surface potential paraphrases for review. Similarity alone is never a verdict."""
    import itertools
    import re

    def grams(title):
        clean = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", title.lower())
        return {clean[i : i + 2] for i in range(len(clean) - 1)}

    def spans(card):
        return {
            (e["start"], e["end"])
            for e in card.get("evidences", [])
            if isinstance(e.get("start"), int)
            and isinstance(e.get("end"), int)
            and e["end"] > e["start"]
        }

    rows = [(grams(c["title"]), spans(c)) for c in cards]
    pairs = []
    for i, j in itertools.combinations(range(len(rows)), 2):
        x, a = rows[i]
        y, b = rows[j]
        common = len(x & y)
        match = 2 * common / max(1, len(x) + len(y))
        if a & b or (common >= 3 and match >= 0.43) or (common >= 4 and common == min(len(x), len(y))):
            pairs.append((i + 1, j + 1))
    return pairs
