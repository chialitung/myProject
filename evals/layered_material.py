"""Offline material audit. Never sends text, invokes a model or opens a board."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _ratio(n, d):
    return round(n / d, 4) if d else None


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def transcript_path(root, name):
    base = Path(name).name
    for candidate in (root / "docs" / "ai_test" / base, root / "docs" / base):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"找不到材料原文: {base}")


def eligible(c):
    """Blind V11 replay variant, deliberately excludes any adjudication inputs."""
    if c.get("status") == "rejected" or c.get("origin") == "inferred":
        return False
    role = c.get("fact_role")
    if role not in ("action", "agenda", "explicit_risk", "new_requirement"):
        return False
    return not re.search(r"抱歉|不好意思|翻译.{0,6}不准确|已经完成", c.get("evidence_quote", ""))


def baseline(root=ROOT):
    base = root / ".artifacts/live-material"
    output = []
    for path in sorted((base / "adjudications-v11").glob("*.json")):
        gold_file = root / "evals/material_gold" / path.name
        text_file = transcript_path(root, path.stem + ".txt")
        gold = {r["id"]: r["kind"] for r in _read(gold_file)["items"]}
        for run in (1, 2):
            source = base / f"v11-fixed-r{run}/documents" / path.name
            data = _read(source)
            retained = {c["candidate_id"]: c for c in data["candidates"]}
            old_ui = {c["candidate_id"] for c in data["rejected_candidates"]} | retained.keys()
            blind = {cid for cid, c in retained.items() if eligible(c)}
            review = _read(path)[f"v11_r{run}"]
            fp = {
                a["prediction_id"]: a["category"]
                for a in review["prediction_assessments"]
                if a["category"] != "correct_extra"
            }
            coverage = review["gold_assessments"]
            correct = {
                g["gold_id"]: g["prediction_id"]
                for g in coverage
                if g["status"] == "covered"
                and retained[g["prediction_id"]]["kind"] == gold[g["gold_id"]]
            }
            output.append(
                dict(
                    material=path.stem,
                    run=run,
                    retained=len(retained),
                    pending=len(old_ui),
                    fp=len(fp),
                    errors=Counter(fp.values()),
                    missed=sum(g["status"] == "missed" for g in coverage),
                    partial=sum(g["status"] == "partial" for g in coverage),
                    complete_same_kind=len(correct),
                    oracle_remaining=len(retained.keys() - fp.keys()),
                    rule_main=len(blind),
                    rule_fp=len(blind & fp.keys()),
                    displaced=[i for i, cid in correct.items() if cid not in blind],
                    ids=[
                        dict(
                            id=cid,
                            rejected=cid not in retained,
                            rule_main=cid in blind,
                            issue=fp.get(cid),
                        )
                        for cid in sorted(old_ui)
                    ],
                    assessments=coverage,
                    hashes={
                        str(p.relative_to(root)): _digest(p)
                        for p in (text_file, source, path, gold_file)
                    },
                )
            )
    if not output:
        raise ValueError("未找到本地两轮历史标注")
    return output


def one_to_one(edges):
    assigned = {}

    def place(key, visited):
        for cid in edges[key]:
            if cid in visited:
                continue
            visited.add(cid)
            if cid not in assigned or place(assigned[cid], visited):
                assigned[cid] = key
                return True
        return False

    for key in edges:
        place(key, set())
    return assigned


def score(labels, assessed):
    """Consumes independent semantic judgements, never infers support from string overlap."""
    fact_ids = {f["id"] for f in labels["facts"]}
    complete = {
        f["id"] for f in assessed["facts"] if f["body"] == "complete" and f["supported"] and f["located"]
    } & fact_ids
    primary = [c for c in assessed["cards"] if c["layer"] == "primary"]
    edges = {}
    for action in labels["actions"]:
        edges[action["id"]] = [
            c["id"]
            for c in primary
            if action["id"] in c["intents"]
            and action["kind"] == c["kind"]
            and c["supported"]
            and c["located"]
            and set(action["facts"]) <= set(c["complete_body_facts"]) & complete
        ]
    pairs = one_to_one(edges)
    correct = set(pairs.values())
    critical = [f["id"] for f in labels["facts"] if f.get("critical") and f["id"] not in complete]
    critical.extend(a["id"] for a in labels["actions"] if a.get("critical") and a["id"] not in correct)
    return dict(
        coverage=_ratio(len(complete), len(fact_ids)),
        precision=_ratio(len(correct), len(primary)),
        recall=_ratio(len(correct), len(edges)),
        critical_missed=critical,
        false_positive=len(primary) - len(correct),
        matched=sorted(correct),
        missing=sorted(fact_ids - complete),
        evidence_misaligned=sum(not c["located"] for c in primary),
        reversals=[f["id"] for f in assessed["facts"] if f["body"] == "reversed"],
    )


def score_targets(expected, actual):
    expected = {r["id"]: r for r in expected}
    offered = [r for r in actual if r["op"] in ("update", "link") and r.get("target")]
    needed = [r for r in expected.values() if r["op"] in ("update", "link") and r.get("target")]

    def valid(r):
        e = expected.get(r["id"], {})
        return all(r.get(k) == e.get(k) for k in ("op", "kind", "target")) and set(
            r.get("fields", [])
        ) == set(e.get("fields", []))

    correct = {r["id"] for r in offered if valid(r)}
    return dict(
        precision=_ratio(len(correct), len(offered)),
        coverage=_ratio(len(correct), len(needed)),
        confusion=Counter(expected.get(r["id"], {}).get("op", "extra") + "/" + r["op"] for r in actual),
        incorrect=[r["id"] for r in actual if not valid(r)],
    )


def stability(reports):
    pairs = itertools.combinations([set(r["matched"]) for r in reports], 2)
    return min((_ratio(len(a & b), len(a | b)) for a, b in pairs if a | b), default=None)


def span_diagnostic(report, gold):
    """V11-compatible automatic alignment. This is not a semantic assessment."""
    from evals.live_material import match_candidates, prf_by_kind

    cards = [c for c in report["candidates"] if c.get("layer", "primary") == "primary"]
    pairs = match_candidates(cards, gold)
    metrics = prf_by_kind(cards, gold, pairs)
    matched = [gold[g]["id"] for _, g in pairs["matched_pairs"]]
    coverage = []
    for g in gold:
        if type(g.get("start")) is not int or type(g.get("end")) is not int or g["end"] <= g["start"]:
            continue
        hits = set()
        for fact in report.get("analysis", {}).get("facts", []):
            e = fact["evidence"]
            hits.update(range(max(g["start"], e["start"]), min(g["end"], e["end"])))
        coverage.append({"id": g["id"], "ratio": _ratio(len(hits), g["end"] - g["start"])})
    return {
        "legacy_alignment": metrics,
        "matched": matched,
        "overlap": coverage,
        "reference_spans": len(coverage),
        "at_least_half": sum(i["ratio"] >= 0.5 for i in coverage),
    }


def trial(path):
    report = _read(path)
    analysis = report.get("analysis") or {}
    usage = report["usage"]
    groups = report.get("review_groups") or {}
    text = transcript_path(ROOT, report["document"]).read_text(encoding="utf-8")
    spans = [f["evidence"] for f in analysis.get("facts", [])]
    invalid = sum(text[e["start"] : e["end"]] != e["quote"] for e in spans)
    gold = _read(ROOT / "evals/material_gold" / path.name)["items"]
    return dict(
        diagnostic=span_diagnostic(report, gold),
        document=report["document"],
        status=report["status"],
        model=report["model"],
        complete=bool(report["status"] == "succeeded" and analysis and not analysis["incomplete"]),
        length=len(text),
        facts=len(spans),
        misaligned=invalid,
        quarantine=len(analysis.get("quarantine", [])),
        topics=len(analysis.get("topics", [])),
        sections=len({t.get("heading") for t in analysis.get("topics", []) if t.get("heading")}),
        layers={k: len(v) for k, v in groups.items()},
        resplits=report["stats"].get("resplits"),
        cache_hits=report["stats"].get("cache_hits"),
        errors=Counter(e.get("reason", e.get("type")) for e in report.get("errors", [])),
        cost=report["cost_yuan"],
        per_10k=round(report["cost_yuan"] * 10000 / len(text), 4),
        seconds=round(report["latency_ms"] / 1000, 1),
        usage=usage,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线核对历史候选、分流及试跑成本")
    parser.add_argument("--trial", type=Path, action="append", default=[])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = baseline()
    summary = [
        {
            k: v
            for k, v in r.items()
            if k not in ("hashes", "ids", "assessments", "material", "displaced")
        }
        | {"displaced": len(r["displaced"])}
        for r in rows
    ]
    trials = [
        dict(trial(p), run=directory.name)
        for directory in args.trial
        for p in sorted((directory / "documents").glob("*.json"))
    ]
    args.out.write_text(json.dumps(dict(baseline=rows, trials=trials), ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False))
    print(
        json.dumps(
            [{k: v for k, v in t.items() if k not in ("diagnostic", "usage")} for t in trials],
            ensure_ascii=False,
        )
    )
