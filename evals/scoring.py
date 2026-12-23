"""Metric scoring helpers for offline AI evaluation."""

from __future__ import annotations

import math


def ratio(hit: int, total: int) -> float:
    return 1.0 if total == 0 else hit / total


def percentile_nearest_rank(samples: list[float], pct: float = 0.95) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = math.ceil(pct * len(ordered)) - 1
    idx = max(0, min(len(ordered) - 1, idx))
    return float(ordered[idx])


def gate_result(value: float | int | bool, op: str, threshold: float, details: dict | None = None) -> dict:
    ops = {
        "==": lambda a, b: a == b,
        "<=": lambda a, b: a <= b,
        ">=": lambda a, b: a >= b,
        "<": lambda a, b: a < b,
        ">": lambda a, b: a > b,
    }
    passed = bool(ops[op](value, threshold))
    return {
        "pass": passed,
        "measured": value,
        "op": op,
        "threshold": threshold,
        "details": details or {},
    }
