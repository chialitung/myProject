"""Normalized lookup context for pure record validators."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _to_map(value: Any) -> dict:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        out = {}
        for k, v in value.items():
            if isinstance(v, Mapping):
                out[int(k) if str(k).isdigit() else k] = v
            else:
                key = int(k) if str(k).isdigit() else k
                out[key] = {"id": v if isinstance(v, int) else key}
        return out
    out = {}
    for item in value:
        if isinstance(item, Mapping) and item.get("id") is not None:
            out[item["id"]] = item
        elif isinstance(item, int) and type(item) is int:
            out[item] = {"id": item}
    return out


class RecordContext:
    def __init__(
        self,
        ctx: Mapping | None = None,
        *,
        modules=None,
        stages=None,
        tasks=None,
        risks=None,
        agendas=None,
        records=None,
        links=None,
        progress=None,
    ) -> None:
        src = dict(ctx or {}) if isinstance(ctx, Mapping) else {}
        for name, val in (
            ("modules", modules), ("stages", stages), ("tasks", tasks),
            ("risks", risks), ("agendas", agendas), ("records", records),
            ("links", links), ("progress", progress),
        ):
            if val is not None:
                src[name] = val

        ids = src.get("ids") if isinstance(src.get("ids"), Mapping) else {}
        self._maps: dict[str, dict] = {}
        self.provided: dict[str, bool] = {}
        for kind, key in (
            ("module", "modules"), ("stage", "stages"),
            ("task", "tasks"), ("risk", "risks"), ("agenda", "agendas"),
        ):
            raw = src.get(key, ids.get(kind))
            self._maps[kind] = _to_map(raw)
            self.provided[kind] = raw is not None

        unified = src.get("records")
        if unified is not None:
            umap = _to_map(unified)
            for row in umap.values():
                k = row.get("kind") if isinstance(row, Mapping) else None
                if k in ("task", "risk", "agenda"):
                    self._maps[k].setdefault(row["id"], row)
            for k in ("task", "risk", "agenda"):
                self.provided[k] = True

        self.links = src.get("links", src.get("record_links"))
        self.progress = src.get("progress")

    def get(self, kind: str, uid: Any) -> dict | None:
        row = self._maps.get(kind, {}).get(uid)
        return dict(row) if isinstance(row, Mapping) else None

    def exists(self, kind: str, uid: Any) -> bool:
        if uid in self._maps.get(kind, {}):
            return True
        return not self.provided.get(kind, False)

    def progress_ids(self, kind: str, uid: int) -> set[str] | None:
        row = self._maps.get(kind, {}).get(uid)
        if isinstance(row, Mapping) and row.get("progress") is not None:
            entries = row["progress"]
            return {
                e["id"] for e in entries
                if isinstance(e, Mapping) and isinstance(e.get("id"), str)
            }
        if isinstance(self.progress, Mapping):
            for key in ((kind, uid), f"{kind}:{uid}", uid):
                if key in self.progress:
                    entries = self.progress[key] or []
                    return {
                        e["id"] for e in entries
                        if isinstance(e, Mapping) and isinstance(e.get("id"), str)
                    }
        return None
