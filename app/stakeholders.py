"""Local project directory. Historical board records retain their original owner text."""

import json
import re

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


SCHEMA = """CREATE TABLE IF NOT EXISTS stakeholders(
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    role TEXT NOT NULL, active INTEGER NOT NULL CHECK(active IN (0,1)),
    revision INTEGER NOT NULL DEFAULT 1, aliases TEXT NOT NULL DEFAULT '[]')"""


class Person(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    id: int | None = Field(default=None, gt=0)
    revision: int = Field(default=0, ge=0)
    name: str = Field(min_length=1, max_length=100)
    role: str = Field(min_length=1, max_length=500)
    active: bool = True


def directory(con):
    if not con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='stakeholders'"
    ).fetchone():
        return []
    return [
        dict(row, active=bool(row["active"]), aliases=json.loads(row["aliases"]), reporter=i == 0)
        for i, row in enumerate(con.execute("SELECT * FROM stakeholders ORDER BY id"))
    ]


def install(app, prefix, store):
    @app.get(prefix + "/stakeholders")
    def people():
        with store.transaction() as con:
            return {"people": directory(con)}

    @app.post(prefix + "/stakeholders")
    def save(person: Person):
        name = " ".join(person.name.split())
        if not re.fullmatch(r"[A-Za-z]+(?:[ .’'-]+[A-Za-z]+)*\.?", name):
            raise HTTPException(422, "请填写英文姓名，例如 Alex Smith。")
        with store.transaction(write=True) as con:
            con.execute(SCHEMA)
            rows = directory(con)
            old = next((r for r in rows if r["id"] == person.id), None)
            if person.id is not None and not old:
                raise HTTPException(404, "找不到该联系人。")
            if person.revision != (old["revision"] if old else 0):
                raise HTTPException(409, "联系人已更新，请取消编辑并重新载入。")
            if not person.active and (not old or old["reporter"]):
                raise HTTPException(422, "新增联系人和周报汇报人须保持启用。")
            for row in rows:
                if row != old and any(n.lower() == name.lower() for n in [row["name"], *row["aliases"]]):
                    raise HTTPException(409, "姓名已使用，请检查名单及停用的联系人。")
            if old:
                aliases = [n for n in [*old["aliases"], old["name"]] if n.lower() != name.lower()]
                con.execute(
                    """UPDATE stakeholders SET name=?, role=?, active=?, aliases=?,
                       revision=revision+1 WHERE id=?""",
                    (name, person.role, person.active, json.dumps(aliases), person.id),
                )
            else:
                con.execute(
                    "INSERT INTO stakeholders(name,role,active) VALUES (?,?,1)", (name, person.role)
                )
            result = {"people": directory(con)}
        try:
            from app import knowledge_index

            knowledge_index.notify_sources(store, "people")
        except Exception:  # noqa: BLE001 - index maintenance never blocks saves
            pass
        return result
