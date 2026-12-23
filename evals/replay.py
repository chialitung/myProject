"""Replay fixture generation and ReplayProvider construction (fully offline)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.modules.ai.gateway import ReplayProvider
from app.modules.ai.jsonutil import canonical_json, sha256_hex

REPLAY_DIR = Path(__file__).resolve().parent / "replay"


def replay_key(purpose: str, system_prompt: str, user_payload: Any) -> str:
    return sha256_hex(purpose + system_prompt + canonical_json(user_payload))


def save_replay_fixtures(directory: str | Path | None = None) -> list[Path]:
    """Export deterministic fixture JSON files into evals/replay/ for audit and offline replay."""
    target = Path(directory) if directory is not None else REPLAY_DIR
    target.mkdir(parents=True, exist_ok=True)
    samples = [
        {
            "case_id": "precheck_polish_ok",
            "purpose": "precheck_deep",
            "prompt_version": "precheck_deep.v2",
            "user_payload": {
                "kind": "task",
                "candidate": {"title": "优化列表页加载速度", "detail": "优化首页列表加载速度"},
                "local_issues": [],
                "similar_records": [],
            },
            "response": {
                "verdict": "ok",
                "findings": [],
            },
        },
        {
            "case_id": "copilot_search_then_final",
            "purpose": "copilot_chat",
            "prompt_version": "copilot_chat.v2",
            "user_payload": {
                "message": "查询支付风险",
                "history": [],
                "tool_history": [],
                "round": 1,
                "max_rounds": 5,
            },
            "response": {
                "tool_calls": [{"tool": "search_records", "args": {"query": "支付", "kind": "risk", "limit": 5}}]
            },
        },
    ]
    paths = []
    for item in samples:
        key = replay_key(item["purpose"], "", item["user_payload"])
        # Also register by real prompt module system prompt at load time via build_case_replay_provider
        record = {
            item["case_id"]: {
                "purpose": item["purpose"],
                "user_payload": item["user_payload"],
                "response": item["response"],
            },
            "_meta": {"note": f"key={key}"},
        }
        p = target / f"{item['case_id']}.json"
        p.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        paths.append(p)
    return paths


def load_case_records(directory: str | Path | None = None) -> dict[str, Any]:
    """Load replay records keyed by full request hash using prompt registry system prompts."""
    from app.modules.ai.prompts import get_prompt

    target = Path(directory) if directory is not None else REPLAY_DIR
    records: dict[str, Any] = {}
    if not target.exists():
        return records
    for path in sorted(target.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        for _cid, entry in data.items():
            if not isinstance(entry, dict) or "purpose" not in entry or "response" not in entry:
                continue
            purpose = entry["purpose"]
            try:
                _pv, sys_prompt, _schema = get_prompt(purpose)
            except KeyError:
                sys_prompt = ""
            key = replay_key(purpose, sys_prompt, entry.get("user_payload", {}))
            records[key] = entry["response"]
    return records


def make_material_replay_provider(scripted_by_purpose: dict[str, Any]) -> ReplayProvider:
    """ReplayProvider backed by a deterministic response generator per case + fallback Fake."""
    from app.modules.ai.providers import FakeProvider

    fallback = FakeProvider(by_purpose=scripted_by_purpose)
    rp = ReplayProvider(records=load_case_records(), fallback=fallback)
    return rp


def match_replay_by_payload(
    purpose: str,
    system_prompt: str,
    user_payload: Any,
    response: Any,
) -> tuple[str, Any]:
    return replay_key(purpose, system_prompt, user_payload), response
