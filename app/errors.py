"""Shared application error type with zero third-party dependencies."""

from __future__ import annotations


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        http_status: int = 422,
        details: dict | list | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.status_code = http_status
        self.details = details

    @property
    def field(self) -> str | None:
        if isinstance(self.details, dict):
            value = self.details.get("field")
            return value if isinstance(value, str) else None
        return None
