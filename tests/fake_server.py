"""A small stand-in for the LexITanon REST API (tests only): the same addresses, answers and errors, with
a trivial "recognition" (it replaces Max Mustermann, 3. Mai 1980 and Berlin) and the options numbering and
dates of LexITanon 0.5."""
from __future__ import annotations

import json
import threading
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

KNOWN = [("Max Mustermann", "personen", "PER", "[NAME]"), ("3. Mai 1980", "datum", "DATUM", "[DATUM]"),
         ("Berlin", "orte", "ORT", "[ORT]")]
GROUPS = ["personen", "organisationen", "orte", "datum", "aktenzeichen", "kontakt", "bank", "steuerid", "kennnummern",
          "gesundheit"]


DATES = {"keep": None, "month": "Mai 1980", "shift": "10. Mai 1980"}   # the stand-in's date modes for 3. Mai 1980


def redact(text: str, groups: List[str], replacement: str, numbering: bool = False, dates: str = "replace",
           date_shift_days: Any = None) -> Dict[str, Any]:
    findings, out, pos = [], "", 0
    hits = sorted((text.find(w), w, g, l, r) for w, g, l, r in KNOWN if w in text and g in groups)
    for start, word, group, label, rep in hits:
        if group == "datum" and dates != "replace":
            if DATES[dates] is None:
                continue
            rep = DATES[dates]
        elif replacement == "block":
            rep = "█" * len(word)
        elif numbering:
            rep = rep[:-1] + "_1]"
        out += text[pos:start] + rep
        pos = start + len(word)
        findings.append({"start": start, "end": pos, "group": group, "key": group, "label": label,
                         "original": word, "replacement": rep})
    res = {"redacted": out + text[pos:], "findings": findings, "warnings": [], "text": text}
    if dates == "shift":
        res["date_shift_days"] = date_shift_days or 7
    if dates == "month":
        res["warnings"].append("1 Datumsangabe ohne genauen Tag wurde wie bisher ersetzt.")
    return res


def redact_options(opts: Dict[str, Any], groups: List[str]) -> Dict[str, Any]:
    return {"groups": opts.get("groups", groups), "replacement": opts.get("replacement", "label"),
            "numbering": bool(opts.get("numbering", False)), "dates": opts.get("dates", "replace"),
            "date_shift_days": opts.get("date_shift_days")}


class State:
    def __init__(self) -> None:
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.busy_next = 0          # answer 503 this many times
        self.licence_ok = True
        self.requests: List[Dict[str, Any]] = []
        self.lock = threading.Lock()
        self.counter = 0


class Handler(BaseHTTPRequestHandler):
    state: State

    def log_message(self, *a: Any) -> None:
        pass

    def send(self, status: int, body: Any = None, ctype: str = "application/json; charset=utf-8", headers: Dict[str, str] = {}) -> None:
        data = b"" if body is None else body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        if data:
            self.send_header("Content-Type", ctype)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def error(self, status: int, code: str, message: str, headers: Dict[str, str] = {}) -> None:
        self.send(status, {"error": {"code": code, "message": message}}, headers=headers)

    def guard(self) -> bool:
        s = self.state
        with s.lock:
            if s.busy_next > 0:
                s.busy_next -= 1
                self.error(503, "busy", "Ausgelastet. Bitte später erneut versuchen.", {"Retry-After": "0"})
                return False
        if not s.licence_ok:
            self.error(402, "licence", "LexITanon ist noch nicht aktiviert.")
            return False
        return True

    def do_GET(self) -> None:
        s, path = self.state, self.path.split("?")[0]
        s.requests.append({"method": "GET", "path": self.path})
        if path == "/api/v1/info":
            return self.send(200, {"name": "LexITanon", "version": "0.2.2", "edition": "server",
                                   "model": {"release": "1.3.3", "labels": 37, "notice": "Copyright"},
                                   "rules": {"version": "4", "sha256": "00"},
                                   "license": {"status": "valid" if s.licence_ok else "invalid", "code": "ok",
                                               "licence_key": "LXK-•••••-•••••-ABCDE", "customer": "Kanzlei Muster",
                                               "machine_id": "LXM1-SECRET", "edition": "server"},
                                   "limits": {"max_upload_mb": 150}})
        if path == "/api/v1/settings":
            return self.send(200, {"groups": [{"id": g, "name": g.title(), "placeholders": "", "default": True} for g in GROUPS]})
        parts = path.split("/")
        if len(parts) >= 5 and parts[3] == "jobs":
            job = s.jobs.get(parts[4])
            if not job:
                return self.error(404, "not_found", "Auftrag unbekannt oder bereits gelöscht.")
            if len(parts) == 5:
                if job["status"] == "queued":   # the first look: queued, then done
                    job["status"] = "running"
                    return self.send(200, {"job_id": parts[4], "status": "queued", "queue_position": 1})
                job["status"] = "failed" if job.get("fail") else "done"
                body = {"job_id": parts[4], "status": job["status"], "filename": job["filename"]}
                if job.get("fail"):
                    body["error"] = {"code": "no_text_layer", "message": "Das PDF hat keine Textebene.", "status": 422}
                else:
                    body["findings"] = job["result"]["findings"]
                    body["pages"] = 1
                    if "date_shift_days" in job["result"]:   # as LexITanon: in the status, not in the result JSON
                        body["date_shift_days"] = job["result"]["date_shift_days"]
                return self.send(200, body)
            if job["status"] != "done":
                return self.error(409, "not_ready", "Der Auftrag ist noch nicht fertig.")
            fmt = self.path.split("format=")[-1] if "format=" in self.path else "pdf"
            if fmt == "pdf":
                return self.send(200, b"%PDF-1.7\n" + job["result"]["redacted"].encode() + b"\n%%EOF", "application/pdf")
            if fmt == "txt":
                return self.send(200, job["result"]["redacted"].encode(), "text/plain; charset=utf-8")
            return self.send(200, {k: v for k, v in job["result"].items() if k != "date_shift_days"})
        self.error(404, "not_found", "Unbekannte Adresse.")

    def do_POST(self) -> None:
        s = self.state
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        s.requests.append({"method": "POST", "path": self.path, "headers": dict(self.headers), "body": raw})
        if not self.guard():
            return
        if self.path == "/api/v1/redact-text":
            b = json.loads(raw)
            groups = b.get("groups", GROUPS)
            bad = [g for g in groups if g not in GROUPS]
            if bad:
                return self.error(400, "bad_options", f"Unbekannte Gruppe in groups: {bad[0]}")
            if not b.get("text"):
                return self.error(400, "empty_text", "Der Text ist leer.")
            return self.send(200, redact(b["text"], **redact_options(b, GROUPS)))
        if self.path == "/api/v1/jobs":
            msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
            fields = {p.get_param("name", header="content-disposition"): p for p in msg.iter_parts()}
            f = fields["file"]
            opts = json.loads(fields["options"].get_payload(decode=True)) if "options" in fields else {}
            text = f.get_payload(decode=True).decode("utf-8", "replace")
            with s.lock:
                s.counter += 1
                job_id = f"{s.counter:032x}"
            s.jobs[job_id] = {"status": "queued", "filename": f.get_filename(), "fail": "KEINE-TEXTEBENE" in text,
                              "options": opts, "result": redact(text, **redact_options(opts, GROUPS))}
            return self.send(202, {"job_id": job_id, "status": "queued", "queue_position": 1})
        self.error(404, "not_found", "Unbekannte Adresse.")

    def do_DELETE(self) -> None:
        parts = self.path.split("/")
        if self.state.jobs.pop(parts[4], None) is None:
            return self.error(404, "not_found", "Auftrag unbekannt oder bereits gelöscht.")
        self.send(204)


def start() -> tuple:
    state = State()
    handler = type("H", (Handler,), {"state": state})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state, f"http://127.0.0.1:{srv.server_address[1]}"
