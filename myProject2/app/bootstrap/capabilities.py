"""Capability flags computed from actual configured providers for session/bootstrap."""

from __future__ import annotations

import os
from pathlib import Path


def current_capabilities(db_path: str | Path) -> dict[str, bool]:
    from app.modules.ai.config import public_ai_config
    from app.platform.mail.mailer import load_smtp_config

    try:
        ai = public_ai_config(db_path)
        script = os.environ.get("TM_BOARD2_AI_SCRIPT_FILE")
        ai_ok = bool(ai.get("configured")) or bool(script and Path(script).is_file())
    except Exception:
        ai_ok = False
    vec_py = os.environ.get("TM_BOARD2_VECTOR_PYTHON")
    vector_ok = bool(vec_py and Path(vec_py).is_file())
    try:
        smtp = load_smtp_config(db_path)
        email_ok = bool(smtp.get("host") and smtp.get("from_addr") and smtp.get("password"))
    except Exception:
        email_ok = False
    return {"ai": ai_ok, "vector": vector_ok, "email": email_ok}
