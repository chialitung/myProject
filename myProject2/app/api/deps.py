"""FastAPI dependencies shared by v2 routers."""

from __future__ import annotations

from pathlib import Path

from fastapi import Request

from app.bootstrap.context import AppContext
from app.platform.db.uow import UnitOfWork
from app.platform.events.hub import EventHub
from app.platform.security.concurrency import (
    if_match_dependency,
    parse_if_match,
    verify_if_match,
)
from app.platform.security.idempotency import idempotency_key_dependency

__all__ = [
    "get_context",
    "get_db_path",
    "get_hub",
    "get_uow",
    "if_match_dependency",
    "idempotency_key_dependency",
    "parse_if_match",
    "verify_if_match",
]


def get_context(request: Request) -> AppContext:
    return request.app.state.ctx


def get_db_path(request: Request) -> Path:
    return request.app.state.ctx.db_path


def get_hub(request: Request) -> EventHub:
    return request.app.state.ctx.hub


def get_uow(request: Request) -> UnitOfWork:
    return get_context(request).uow()
