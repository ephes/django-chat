"""Log format for failed requests that leaves out what visitors or editors sent."""

from __future__ import annotations

import logging
import traceback
from contextlib import suppress
from copy import copy
from typing import Any

from django.urls import resolve


class FailedRequestFormatter(logging.Formatter):
    """Log where a request failed without the values that caused it.

    An exception message can quote form input (``int()``) or a whole database row
    (PostgreSQL), so only the exception class and the code lines are logged. URL
    parameters named like a token (password reset, newsletter) are masked, and
    so is a path that matches no URL pattern.
    """

    def format(self, record: logging.LogRecord) -> str:
        record = copy(record)  # other handlers must not see these changes
        message = record.getMessage()
        for part in _private_url_parts(getattr(record, "request", None)):
            message = message.replace(part, "***")
        record.msg, record.args = message, None
        record.exc_text = None
        return super().format(record)

    def formatException(self, ei: Any) -> str:
        parts: list[str] = []
        seen: set[int] = set()
        exc: BaseException | None = ei[1]
        while exc is not None and id(exc) not in seen:
            seen.add(id(exc))
            trace = "".join(traceback.format_tb(exc.__traceback__))
            name = f"{type(exc).__module__}.{type(exc).__qualname__}"
            parts.append(f"Traceback (most recent call last):\n{trace}{name}")
            exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
        return "\n\nCaused by or raised while handling:\n\n".join(parts)


def _private_url_parts(request: Any) -> list[str]:
    """Tokens in the path, or the whole path when Django does not know the URL."""
    if request is None:
        return []
    matches = []
    # A token URL without its final slash matches only Wagtail's page route.
    for path in (request.path_info, f"{request.path_info}/"):
        with suppress(Exception):  # unknown URL, or the URL configuration is broken
            matches.append(resolve(path))
    if not matches:
        return [_escaped(request.path)]
    return [
        _escaped(value)
        for match in matches
        for name, value in match.kwargs.items()
        if "token" in name and value
    ]


def _escaped(value: str) -> str:
    # Django logs the path in this form.
    return value.encode("unicode_escape").decode("ascii")
