"""Test helpers to mount feature routers on create_app without editing app/main.py."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from fastapi import FastAPI
from fastapi.routing import APIRouter

from app.main import create_app


def mount_routers(app: FastAPI, routers: Iterable[APIRouter]) -> FastAPI:
    for r in routers:
        app.include_router(r)
    catchalls = [r for r in app.router.routes if getattr(r, "path", "") == "/{full_path:path}"]
    rest = [r for r in app.router.routes if getattr(r, "path", "") != "/{full_path:path}"]
    app.router.routes[:] = rest + catchalls
    return app


def build_test_app(
    db_path: str | Path,
    routers: Iterable[APIRouter],
    *,
    start_background: bool = False,
    enable_jobs: bool = True,
    **kwargs,
) -> FastAPI:
    app = create_app(
        db_path,
        start_background=start_background,
        enable_jobs=enable_jobs,
        **kwargs,
    )
    return mount_routers(app, routers)
