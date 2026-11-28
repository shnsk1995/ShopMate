"""Errors shared by tools and repositories. Matches the error shape in contracts/tools.json."""
from __future__ import annotations


class ToolError(Exception):
    def __init__(self, code: str, message: str = "", retryable: bool = False):
        super().__init__(message or code)
        self.code, self.message, self.retryable = code, message or code, retryable
