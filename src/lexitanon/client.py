"""Client for the REST API of LexITanon (Server edition), Python standard library only.

    from lexitanon import Client

    lx = Client("http://lexitanon-server:8471")
    print(lx.redact_text("Max Mustermann wohnt in Berlin.").redacted)   # [NAME] wohnt in [ORT].
    lx.redact_file("Urteil.pdf", "Urteil_pseudonymisiert.pdf")
"""
from __future__ import annotations

import json
import mimetypes
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Union

from . import errors
from .models import Group, JobStatus, Result

PathLike = Union[str, os.PathLike]
DEFAULT_URL = "http://127.0.0.1:8471"
REPLACEMENTS = ("label", "block")   # label = pseudonymize ([NAME]), block = redact (black bars)
FORMATS = ("pdf", "txt", "json")
DATES = ("replace", "keep", "month", "shift")   # dates (LexITanon 0.5 or newer): [DATUM], unchanged, "Mai 2024", shifted


class Client:
    """One LexITanon server.

    url:      the server, e.g. ``http://lexitanon-server:8471`` (``/api/v1`` is added) - the REST port
              (``--api-port``, default 8471) or the port of the browser UI (``--ui-port``, 8470).
              Default: the environment variable ``LEXITANON_URL``, else ``http://127.0.0.1:8471``.
    timeout:  seconds per HTTP request (a PDF job itself may take longer: see ``wait``).
    retries:  how often a request is repeated while LexITanon answers "ausgelastet" (503); it waits as long
              as the server says (Retry-After), at most ``max_wait`` seconds each time.
    """

    def __init__(self, url: Optional[str] = None, timeout: float = 120, retries: int = 5, max_wait: float = 30):
        url = (url or os.environ.get("LEXITANON_URL") or DEFAULT_URL).rstrip("/")
        if not url.endswith("/api/v1"):
            url += "/api/v1"
        self.api = url
        self.timeout = timeout
        self.retries = retries
        self.max_wait = max_wait
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # a local server: no proxy

    # ------------------------------------------------------------------ server
    def info(self) -> Dict[str, Any]:
        """version, KI-Modell, Regeln, Lizenzstatus, Grenzen, Warteschlange"""
        return self._json("GET", "/info")

    def settings(self) -> Dict[str, Any]:
        return self._json("GET", "/settings")

    def groups(self) -> List[Group]:
        """the kinds of data that can be switched on and off (``groups=[...]``), e.g. personen, orte, datum"""
        return [Group.from_json(g) for g in self.settings().get("groups", [])]

    def ready(self) -> bool:
        """True if LexITanon answers and may process documents (valid licence)."""
        try:
            lic = self.info().get("license", {})
        except errors.LexITanonError:
            return False
        return lic.get("status") in ("valid", "not_checked")

    # ------------------------------------------------------------------ text
    def redact_text(self, text: str, groups: Optional[Iterable[str]] = None, replacement: str = "label",
                    numbering: bool = False, dates: Optional[str] = None, date_shift_days: Optional[int] = None) -> Result:
        """Pseudonymizes (``replacement="label"``: [NAME], [DATUM] ...) or redacts (``"block"``) a short text
        at once. ``groups`` limits the kinds of data, e.g. ``["personen", "orte"]``; default: all.

        LexITanon 0.5 or newer: ``numbering=True`` numbers the placeholders ([NAME_1], [NAME_2]; not with
        ``"block"``); ``dates`` is ``"replace"`` ([DATUM], default), ``"keep"``, ``"month"`` ("Mai 2024") or
        ``"shift"`` (all dates moved by the same number of days: ``date_shift_days``, else at random - the
        result names it in ``date_shift_days``)."""
        body: Dict[str, Any] = {"text": text, **_options(groups, replacement, numbering, dates, date_shift_days)}
        return Result.from_json(self._json("POST", "/redact-text", json.dumps(body).encode("utf-8"),
                                           {"Content-Type": "application/json"}))

    # ------------------------------------------------------------------ files (jobs)
    def submit(self, file: Union[PathLike, bytes], filename: Optional[str] = None, groups: Optional[Iterable[str]] = None,
               replacement: str = "label", numbering: bool = False, dates: Optional[str] = None,
               date_shift_days: Optional[int] = None) -> "Job":
        """Hands in a PDF or UTF-8 text file as a job and returns at once (the job is queued).
        The options as for ``redact_text``."""
        if isinstance(file, (bytes, bytearray)):
            data, name = bytes(file), filename or "dokument.pdf"
        else:
            p = Path(file)
            data, name = p.read_bytes(), filename or p.name
        ctype = "application/pdf" if data[:5] == b"%PDF-" else (mimetypes.guess_type(name)[0] or "text/plain")
        boundary = "lexitanon-" + secrets.token_hex(12)
        parts = [_part(boundary, "file", data, name, ctype)]
        opts = _options(groups, replacement, numbering, dates, date_shift_days)
        if opts:
            parts.append(_part(boundary, "options", json.dumps(opts).encode("utf-8")))
        body = b"".join(parts) + f"--{boundary}--\r\n".encode()
        j = self._json("POST", "/jobs", body, {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        return Job(self, str(j["job_id"]))

    def job(self, job_id: str) -> "Job":
        return Job(self, job_id)

    def redact_file(self, file: PathLike, output: Optional[PathLike] = None, format: str = "pdf",
                    groups: Optional[Iterable[str]] = None, replacement: str = "label", timeout: float = 900,
                    numbering: bool = False, dates: Optional[str] = None,
                    date_shift_days: Optional[int] = None) -> Result:
        """Hands in a file, waits for the result, saves it (``output``, as PDF or text) and deletes the job
        on the server. Returns the result with the findings. The options as for ``redact_text``."""
        if format not in ("pdf", "txt"):
            raise ValueError("format: pdf or txt")
        with self.submit(file, groups=groups, replacement=replacement, numbering=numbering, dates=dates,
                         date_shift_days=date_shift_days) as job:
            st = job.wait(timeout)
            if output is not None:
                job.save(output, format)
            return job.result_json(st)

    # ------------------------------------------------------------------ HTTP
    def _request(self, method: str, path: str, body: Optional[bytes] = None,
                 headers: Optional[Dict[str, str]] = None) -> "_Answer":
        url = self.api + path
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(url, data=body, method=method, headers={"Accept": "application/json", **(headers or {})})
            try:
                with self._opener.open(req, timeout=self.timeout) as res:
                    return _Answer(res.status, res.read(), dict(res.headers))
            except urllib.error.HTTPError as e:
                err = errors.from_response(e.code, e.read(), e.headers.get("Retry-After"))
                if isinstance(err, errors.Busy) and attempt < self.retries:
                    time.sleep(min(self.max_wait, err.retry_after or 2 ** attempt))
                    continue
                raise err from None
            except (urllib.error.URLError, OSError) as e:
                reason = getattr(e, "reason", e)
                raise errors.ConnectionFailed(f"LexITanon ist unter {self.api} nicht erreichbar: {reason}") from None
        raise AssertionError("unreachable")

    def _json(self, method: str, path: str, body: Optional[bytes] = None, headers: Optional[Dict[str, str]] = None) -> Any:
        a = self._request(method, path, body, headers)
        return json.loads(a.body.decode("utf-8")) if a.body else {}


class Job:
    """A file handed in to LexITanon. As a context manager it deletes the job (and the result on the
    server) at the end - results are kept only in memory there and deleted after ``--result-ttl`` anyway."""

    def __init__(self, client: Client, job_id: str):
        self.client = client
        self.id = job_id

    def __enter__(self) -> "Job":
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            self.delete()
        except errors.LexITanonError:
            pass

    def __repr__(self) -> str:
        return f"Job({self.id!r})"

    def status(self) -> JobStatus:
        return JobStatus.from_json(self.client._json("GET", f"/jobs/{self.id}"))

    def wait(self, timeout: float = 900, poll: float = 1.0,
             on_status: Optional[Callable[[JobStatus], None]] = None) -> JobStatus:
        """Waits until the job is done; raises JobFailed (with the reason, e.g. a PDF without text layer)
        or Timeout. ``on_status`` is called with every status read (e.g. for a progress display; an
        exception raised there ends the waiting)."""
        end = time.monotonic() + timeout
        while True:
            st = self.status()
            if on_status is not None:
                on_status(st)
            if st.status == "done":
                return st
            if st.status == "failed":
                e = st.error or {}
                raise errors.JobFailed(str(e.get("message", "Der Auftrag ist fehlgeschlagen.")),
                                       status=int(e.get("status", 0) or 0), code=str(e.get("code", "")))
            if time.monotonic() >= end:
                raise errors.Timeout(f"Der Auftrag {self.id} ist nach {timeout:.0f} s nicht fertig (Status: {st.status}).")
            time.sleep(poll)

    def result(self, format: str = "pdf") -> bytes:
        """the result as PDF (``pdf``), text (``txt``, UTF-8) or JSON (``json``)"""
        if format not in FORMATS:
            raise ValueError("format: pdf, txt or json")
        return self.client._request("GET", f"/jobs/{self.id}/result?format={format}").body

    def result_json(self, status: Optional[JobStatus] = None) -> Result:
        """the result with the findings; ``status`` (from ``wait``) adds ``date_shift_days`` if the
        server names it only in the status of the job"""
        r = Result.from_json(json.loads(self.result("json").decode("utf-8")))
        if r.date_shift_days is None and status is not None and status.date_shift_days is not None:
            r = replace(r, date_shift_days=status.date_shift_days)
        return r

    def save(self, path: PathLike, format: str = "pdf") -> Path:
        p = Path(path)
        p.write_bytes(self.result(format))
        return p

    def delete(self) -> None:
        self.client._request("DELETE", f"/jobs/{self.id}")


class _Answer:
    def __init__(self, status: int, body: bytes, headers: Dict[str, str]):
        self.status, self.body, self.headers = status, body, headers


def _options(groups: Optional[Iterable[str]], replacement: str, numbering: bool = False, dates: Optional[str] = None,
             date_shift_days: Optional[int] = None) -> Dict[str, Any]:
    if replacement not in REPLACEMENTS:
        raise ValueError("replacement: label (Pseudonymisierung) or block (Schwärzung)")
    if numbering and replacement == "block":
        raise ValueError("numbering: only with replacement label (nummerierte Platzhalter), not with block")
    if dates is not None and dates not in DATES:
        raise ValueError("dates: replace, keep, month or shift")
    if date_shift_days is not None:
        if dates != "shift":
            raise ValueError("date_shift_days: only with dates shift")
        if isinstance(date_shift_days, bool) or not isinstance(date_shift_days, int) \
                or not -3650 <= date_shift_days <= 3650 or date_shift_days == 0:
            raise ValueError("date_shift_days: a whole number of days from -3650 to 3650, not 0")
    opts: Dict[str, Any] = {}
    if groups is not None:
        opts["groups"] = list(groups)
    if replacement != "label":
        opts["replacement"] = replacement
    if numbering:
        opts["numbering"] = True
    if dates is not None and dates != "replace":
        opts["dates"] = dates
    if date_shift_days is not None:
        opts["date_shift_days"] = date_shift_days
    return opts


def _part(boundary: str, name: str, data: bytes, filename: Optional[str] = None, ctype: Optional[str] = None) -> bytes:
    head = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
    if filename is not None:
        quoted = urllib.parse.quote(filename)
        safe = filename.encode("ascii", "replace").decode().replace('"', "'")
        head += f'; filename="{safe}"; filename*=UTF-8\'\'{quoted}'
    head += "\r\n"
    if ctype:
        head += f"Content-Type: {ctype}\r\n"
    return head.encode("utf-8") + b"\r\n" + data + b"\r\n"
