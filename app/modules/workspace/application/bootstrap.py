"""Lightweight workspace bootstrap metadata without record detail lists."""

from __future__ import annotations

import sqlite3

from app.modules.workspace.queries import list_stakeholders, module_tree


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
        "preferences": {"theme": "jade"},
    }
