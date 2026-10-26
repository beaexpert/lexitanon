"""Errors of the LexITanon REST API.

Every error answer of LexITanon is JSON: ``{"error": {"code": "...", "message": "..."}}``. The message is
German and meant for people; ``code`` is stable and meant for programs.
"""
from __future__ import annotations

from typing import Optional


class LexITanonError(Exception):
    """An error answer of LexITanon, or no answer at all (``status`` 0)."""

    def __init__(self, message: str, status: int = 0, code: str = "", retry_after: Optional[int] = None):
        super().__init__(message)
        self.message = message
        self.status = status          # HTTP status, 0 = no connection
        self.code = code              # e.g. "bad_options", "not_ready", "busy"
        self.retry_after = retry_after  # seconds (503), if the server says so

    def __str__(self) -> str:
        where = f"HTTP {self.status}" if self.status else "keine Verbindung"
        return f"{self.message} ({where}{', ' + self.code if self.code else ''})"


class ConnectionFailed(LexITanonError):
    """LexITanon is not reachable (address, port, firewall, not started)."""


class BadRequest(LexITanonError):
    """400 - e.g. an unknown key in ``groups`` or an empty text."""


class SessionOnly(LexITanonError):
    """401 - the Desktop edition: its API serves only its own browser page, there is no REST API.
    The REST API is part of the Server edition."""


class LicenceRequired(LexITanonError):
    """402 - no valid licence (not activated, expired, released)."""


class Forbidden(LexITanonError):
    """403 - a request from another website, or not from this machine (``--bind 127.0.0.1``)."""


class NotFound(LexITanonError):
    """404 - the job is unknown or already deleted (results are deleted after ``--result-ttl``)."""


class NotReady(LexITanonError):
    """409 - the result is not ready yet."""


class FileTooLarge(LexITanonError):
    """413 - the file is larger than ``--max-upload-mb``."""


class UnsupportedFile(LexITanonError):
    """415 - only PDF and UTF-8 text."""


class NoTextLayer(LexITanonError):
    """422 - a scanned PDF without a text layer (run OCR first)."""


class Busy(LexITanonError):
    """503 - the queue is full; ``retry_after`` says when to try again."""


class JobFailed(LexITanonError):
    """The job ended with an error (``status`` of the job: failed)."""


class Timeout(LexITanonError):
    """The job was not done within the given time."""


_BY_STATUS = {400: BadRequest, 401: SessionOnly, 402: LicenceRequired, 403: Forbidden, 404: NotFound,
              409: NotReady, 413: FileTooLarge, 415: UnsupportedFile, 422: NoTextLayer, 503: Busy}


def from_response(status: int, body: bytes, retry_after: Optional[str] = None) -> LexITanonError:
    """the matching error for an HTTP error answer of LexITanon"""
    import json

    code, message = "", ""
    try:
        err = json.loads(body.decode("utf-8")).get("error", {})
        code, message = str(err.get("code", "")), str(err.get("message", ""))
    except (ValueError, AttributeError):
        pass
    if not message:
        message = f"Unerwartete Antwort von LexITanon (HTTP {status})."
    if status == 401:
        message += " Die REST-Schnittstelle gehört zur Server-Ausgabe von LexITanon."
    seconds = int(retry_after) if retry_after and retry_after.isdigit() else None
    cls = _BY_STATUS.get(status, LexITanonError)
    return cls(message, status=status, code=code, retry_after=seconds)
