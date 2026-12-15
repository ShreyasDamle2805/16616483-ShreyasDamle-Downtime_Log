"""Application errors that map cleanly to API responses."""

from __future__ import annotations


class DomainError(Exception):
    """A rule violation with a stable machine-readable code."""

    def __init__(self, code: str, message: str, status: int = 400, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details
