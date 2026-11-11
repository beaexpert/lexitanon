"""Results of the LexITanon REST API as small, typed objects."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class Finding:
    """One replaced piece of text. ``start``/``end`` count characters (Unicode code points) in ``text``
    of the result - the text as LexITanon read it."""

    start: int
    end: int
    group: str          # the kind of data, e.g. "personen", "orte" (see Client.groups())
    key: str            # technical key, e.g. "anschrift"
    label: str          # e.g. "PER", "ANSCHRIFT"
    original: str
    replacement: str    # e.g. "[NAME]", or the bar for redaction

    @classmethod
    def from_json(cls, j: Dict[str, Any]) -> "Finding":
        return cls(start=int(j["start"]), end=int(j["end"]), group=str(j.get("group", "")), key=str(j.get("key", "")),
                   label=str(j.get("label", "")), original=str(j.get("original", "")),
                   replacement=str(j.get("replacement", "")))


@dataclass(frozen=True)
class Result:
    """A pseudonymized or redacted text: ``redacted`` is the result, ``text`` the input as read."""

    redacted: str
    findings: List[Finding]
    warnings: List[str] = field(default_factory=list)
    text: str = ""
    date_shift_days: Optional[int] = None   # only with dates="shift": the shift used, in days

    @classmethod
    def from_json(cls, j: Dict[str, Any]) -> "Result":
        shift = j.get("date_shift_days")
        return cls(redacted=str(j.get("redacted", "")), findings=[Finding.from_json(f) for f in j.get("findings", [])],
                   warnings=[str(w) for w in j.get("warnings", [])], text=str(j.get("text", "")),
                   date_shift_days=int(shift) if isinstance(shift, (int, float)) and not isinstance(shift, bool) else None)

    def count_by_group(self) -> Dict[str, int]:
        """number of findings per kind of data, e.g. {"personen": 12, "datum": 7}"""
        out: Dict[str, int] = {}
        for f in self.findings:
            out[f.group] = out.get(f.group, 0) + 1
        return out


@dataclass(frozen=True)
class Group:
    """A kind of data that can be switched on and off (``groups``), e.g. "personen"."""

    id: str
    name: str
    placeholders: str
    default: bool

    @classmethod
    def from_json(cls, j: Dict[str, Any]) -> "Group":
        return cls(id=str(j["id"]), name=str(j.get("name", "")), placeholders=str(j.get("placeholders", "")),
                   default=bool(j.get("default", True)))


@dataclass(frozen=True)
class JobStatus:
    """The state of a job: ``status`` is queued, running, done or failed."""

    job_id: str
    status: str
    filename: str = ""
    queue_position: Optional[int] = None
    seconds: Optional[float] = None
    pages: Optional[int] = None
    findings: Optional[List[Finding]] = None
    error: Optional[Dict[str, Any]] = None
    warnings: List[str] = field(default_factory=list)
    date_shift_days: Optional[int] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_json(cls, j: Dict[str, Any]) -> "JobStatus":
        f = j.get("findings")
        shift = j.get("date_shift_days")
        return cls(job_id=str(j["job_id"]), status=str(j.get("status", "")), filename=str(j.get("filename", "")),
                   queue_position=j.get("queue_position"), seconds=j.get("seconds"), pages=j.get("pages"),
                   findings=[Finding.from_json(x) for x in f] if isinstance(f, list) else None,
                   error=j.get("error"), warnings=[str(w) for w in j.get("warnings", []) or []],
                   date_shift_days=int(shift) if isinstance(shift, (int, float)) and not isinstance(shift, bool) else None,
                   raw=j)

    @property
    def finished(self) -> bool:
        return self.status in ("done", "failed")
