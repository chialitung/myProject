"""Lightweight workspace bootstrap metadata without record detail lists."""

from __future__ import annotations

import sqlite3

from app.modules.workspace.queries import list_stakeholders, module_tree


def current_capabilities_for_row(conn: sqlite3.Connection) -> dict:
    from app.bootstrap.capabilities import current_capabilities

    row = conn.execute("PRAGMA database_list").fetchone()
    db_file = row[2] if row else None
    if not db_file:
        return {"ai": False, "vector": False, "email": False}
    return current_capabilities(db_file)


def bootstrap_data(conn: sqlite3.Connection, project_row: dict | None = None) -> dict:
    project = project_row
    if project is None:
        cur = conn.execute("SELECT * FROM projects WHERE id = 1")
        row = cur.fetchone()
        cols = [d[0] for d in cur.description] if cur.description else []
        project = dict(zip(cols, row)) if row else {
            "id": 1,
            "name": "",
            "description": "",
            "status": "in_progress",
            "start_date": None,
            "end_date": None,
            "timezone": "UTC",
        }
    return {
        "project": project,
        "modules": module_tree(conn),
        "stakeholders": list_stakeholders(conn),
        "capabilities": current_capabilities_for_row(conn),
        "preferences": {"theme": "jade"},
    }
