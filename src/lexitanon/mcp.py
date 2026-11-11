"""MCP server: ``lexitanon-mcp`` (or ``python -m lexitanon.mcp``).

Lets an AI assistant (Claude Desktop and other MCP clients, in-house agents) pseudonymize or redact documents
through your own LexITanon server before their content goes to an AI model - the model only sees [NAME_1],
[ORT_1] and so on. Model Context Protocol over stdio (JSON-RPC 2.0, one message per line), Python standard
library only.

    LEXITANON_URL=http://lexitanon-server:8471 lexitanon-mcp

Environment:
    LEXITANON_URL          the LexITanon server (default http://127.0.0.1:8471) - the only address used
    LEXITANON_MCP_ORDNER   optional: the folders that datei_pseudonymisieren may read from and write to,
                           separated by os.pathsep (";" on Windows, ":" elsewhere); default: no limit
    LEXITANON_MCP_LOG      log level on stderr: debug, info, warning (default) or error

Privacy: the tools never return the original values of the findings, only the result text, the kind of data,
the replacement and positions in the result text. There is no tool that reverses a pseudonymization.
stdout carries nothing but protocol messages; the log goes to stderr and never contains document text.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import __version__
from .client import DATES, DEFAULT_URL, REPLACEMENTS, Client
from .errors import ConnectionFailed, LexITanonError
from .models import JobStatus, Result

SERVER_NAME = "lexitanon-mcp"
# protocol versions this server speaks, newest first (all use the same tools/* messages)
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
STRUCTURED_SINCE = "2025-06-18"     # structuredContent in tool results
FILE_SUFFIXES = (".pdf", ".txt")
FILE_TIMEOUT = 900                  # seconds for one file job
PROGRESS_EVERY = 2.0                # seconds between progress notifications

log = logging.getLogger("lexitanon.mcp")

# JSON-RPC error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603

INSTRUCTIONS = (
    "LexITanon pseudonymisiert oder schwärzt juristische Dokumente auf dem eigenen LexITanon-Server der Kanzlei. "
    "Für Mandantendokumente: zuerst datei_pseudonymisieren mit dem Pfad der lokalen Datei (PDF oder Text) aufrufen "
    "und nur mit dem zurückgegebenen Text weiterarbeiten - so erreicht das Original das KI-Modell nicht. "
    "Platzhalter wie [NAME_1] oder [ORT_1] unverändert übernehmen; die Originalwerte werden nie zurückgegeben. "
    "Das Ergebnis ist automatisch erstellt und muss von einem Menschen geprüft werden."
)

# ---------------------------------------------------------------------------------------------- tool schemas
_OPTIONS: Dict[str, Any] = {
    "replacement": {
        "type": "string", "enum": list(REPLACEMENTS), "default": "label",
        "description": "label = Pseudonymisierung mit Platzhaltern wie [NAME]; block = Schwärzung mit schwarzen Balken.",
    },
    "groups": {
        "type": "array", "items": {"type": "string"}, "uniqueItems": True,
        "description": "Nur diese Arten von Angaben ersetzen (Kennungen aus dem Werkzeug kategorien, z. B. "
                       "[\"personen\", \"orte\"]). Ohne Angabe: alle Arten, die der Server standardmäßig ersetzt.",
    },
    "numbering": {
        "type": "boolean", "default": False,
        "description": "Nummerierte Platzhalter: [NAME_1], [NAME_2], [FIRMA_1] - dieselbe Person behält ihre Nummer. "
                       "Nur mit replacement label. Empfohlen, wenn das KI-Modell Personen auseinanderhalten soll.",
    },
    "dates": {
        "type": "string", "enum": list(DATES), "default": "replace",
        "description": "Datumsangaben: replace = [DATUM]; keep = unverändert lassen; month = nur Monat und Jahr "
                       "(\"Mai 2024\"); shift = alle um dieselbe Zahl von Tagen verschieben (Abstände bleiben erhalten). "
                       "Geburtsdaten werden immer ersetzt.",
    },
    "date_shift_days": {
        "type": "integer", "minimum": -3650, "maximum": 3650,
        "description": "Nur mit dates shift: um so viele Tage verschieben (nicht 0). Ohne Angabe wählt der Server "
                       "zufällig 4 bis 52 Wochen; dieser Wert wird nicht genannt (er stünde sonst für die echten Daten). "
                       "Nur angeben, wenn der Nutzer einen Wert vorgibt.",
    },
}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "pseudonymisieren_text",
        "title": "Text pseudonymisieren oder schwärzen",
        "description": (
            "Pseudonymisiert (Platzhalter wie [NAME_1]) oder schwärzt einen Text mit dem LexITanon-Server der Kanzlei. "
            "Gibt den bearbeiteten Text und eine Zusammenfassung zurück (Anzahl je Art von Angaben, Hinweise); "
            "die Originalwerte werden nie zurückgegeben. Hinweis: Den Text übergibt das KI-Modell selbst - es kennt "
            "ihn also bereits. Für Dokumente, die das Modell noch nicht gesehen hat, datei_pseudonymisieren verwenden."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "description": "Der zu bearbeitende Text."},
                **_OPTIONS,
                "fundstellen": {
                    "type": "boolean", "default": False,
                    "description": "Zusätzlich jede Ersetzung auflisten: Art, Platzhalter und Position im Ergebnistext "
                                   "(ohne Originalwert).",
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        "annotations": {"title": "Text pseudonymisieren oder schwärzen", "readOnlyHint": True,
                        "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    },
    {
        "name": "datei_pseudonymisieren",
        "title": "Datei pseudonymisieren oder schwärzen",
        "description": (
            "Pseudonymisiert oder schwärzt eine lokale PDF- oder Textdatei mit dem LexITanon-Server der Kanzlei und "
            "speichert das Ergebnis als neue Datei (Standard: neben der Eingabe mit dem Zusatz _pseudonymisiert bzw. "
            "_geschwaerzt). Die Eingabedatei wird nie überschrieben. Gibt den Pfad der Ergebnisdatei und eine "
            "Zusammenfassung zurück, auf Wunsch auch den bearbeiteten Text - nie die Originalwerte. Gescannte PDFs "
            "ohne Textebene brauchen vorher eine Texterkennung (OCR)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "datei": {"type": "string", "minLength": 1,
                          "description": "Pfad der lokalen Datei (.pdf oder .txt), am besten absolut."},
                "ausgabe": {"type": "string", "minLength": 1,
                            "description": "Pfad der Ergebnisdatei (.pdf oder .txt). Standard: neben der Eingabe, "
                                          "z. B. Urteil_pseudonymisiert.pdf."},
                "format": {"type": "string", "enum": ["pdf", "txt"],
                           "description": "Ergebnis als PDF oder als Text. Standard: nach der Endung von ausgabe, "
                                          "sonst wie die Eingabe."},
                "ueberschreiben": {"type": "boolean", "default": False,
                                   "description": "Eine vorhandene Ergebnisdatei ersetzen (nie die Eingabedatei)."},
                "text_zurueckgeben": {"type": "boolean", "default": False,
                                      "description": "Den bearbeiteten Text zusätzlich zurückgeben, damit das KI-Modell "
                                                     "damit weiterarbeiten kann."},
                **_OPTIONS,
            },
            "required": ["datei"],
            "additionalProperties": False,
        },
        "annotations": {"title": "Datei pseudonymisieren oder schwärzen", "readOnlyHint": False,
                        "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    },
    {
        "name": "kategorien",
        "title": "Arten von Angaben",
        "description": "Listet die Arten von Angaben, die LexITanon ersetzen kann (Kennung für groups, Name, "
                       "Beispiele für Platzhalter, standardmäßig an oder aus), und die Arten der Ersetzung.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"title": "Arten von Angaben", "readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "server_info",
        "title": "LexITanon-Server",
        "description": "Version, Ausgabe, KI-Modell, Regeln und Lizenzstatus des LexITanon-Servers "
                       "(ohne Lizenzschlüssel und Kennungen) sowie dessen Adresse.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"title": "LexITanon-Server", "readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
    },
]
_TOOLS_BY_NAME = {t["name"]: t for t in TOOLS}


class ToolError(Exception):
    """An error the AI model should see (a tool result with isError), German."""


class Cancelled(Exception):
    """The client cancelled the request (notifications/cancelled)."""


# ---------------------------------------------------------------------------------------------- validation
_TYPES: Dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}
_TYPE_DE = {"string": "Text", "boolean": "true oder false", "integer": "ganze Zahl", "array": "Liste", "object": "Objekt"}


def validate(schema: Dict[str, Any], args: Dict[str, Any]) -> None:
    """checks the arguments against the (small) JSON Schema of a tool; raises ToolError in German"""
    props = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in args:
            raise ToolError(f"Pflichtangabe fehlt: {name}")
    for name, value in args.items():
        p = props.get(name)
        if p is None:
            known = ", ".join(props) or "keine"
            raise ToolError(f"Unbekannte Angabe: {name} (möglich: {known})")
        typ = p.get("type")
        if typ and not _TYPES[typ](value):
            raise ToolError(f"{name}: erwartet {_TYPE_DE.get(typ, typ)}")
        if "enum" in p and value not in p["enum"]:
            raise ToolError(f"{name}: erlaubt sind {', '.join(map(str, p['enum']))}")
        if typ == "string" and len(value) < p.get("minLength", 0):
            raise ToolError(f"{name}: darf nicht leer sein")
        if typ == "integer" and not p.get("minimum", value) <= value <= p.get("maximum", value):
            raise ToolError(f"{name}: erlaubt sind {p['minimum']} bis {p['maximum']}")
        if typ == "array":
            items = p.get("items", {}).get("type")
            if items and not all(_TYPES[items](v) for v in value):
                raise ToolError(f"{name}: jeder Eintrag muss {_TYPE_DE.get(items, items)} sein")
            if p.get("uniqueItems") and len(set(map(json.dumps, value))) != len(value):
                raise ToolError(f"{name}: Einträge doppelt")


def _client_options(args: Dict[str, Any]) -> Dict[str, Any]:
    """the options for Client.redact_text / submit, checked as far as possible before the server sees them"""
    replacement = args.get("replacement", "label")
    numbering = bool(args.get("numbering", False))
    dates = args.get("dates")
    shift = args.get("date_shift_days")
    if numbering and replacement == "block":
        raise ToolError("numbering geht nur mit replacement label (Pseudonymisierung), nicht mit der Schwärzung.")
    if shift is not None and dates != "shift":
        raise ToolError("date_shift_days geht nur mit dates shift.")
    if shift == 0:
        raise ToolError("date_shift_days darf nicht 0 sein.")
    return {"groups": args.get("groups"), "replacement": replacement, "numbering": numbering, "dates": dates,
            "date_shift_days": shift}


# ---------------------------------------------------------------------------------------------- results
def summary(result: Result, replacement: str, with_findings: bool = False, shift_given: bool = False) -> Dict[str, Any]:
    """what the AI model may see about a result: counts and warnings - never original values. A random date shift
    is NOT given to the model (it could compute the real dates from it); it goes to the log on stderr, which the
    MCP client keeps for the user. A shift the caller chose itself is known to the caller anyway."""
    counts: Dict[str, int] = {}
    for f in result.findings:
        counts[f.group or "sonstige"] = counts.get(f.group or "sonstige", 0) + 1
    out: Dict[str, Any] = {
        "art": "Schwärzung" if replacement == "block" else "Pseudonymisierung",
        "ersetzt": len(result.findings),
        "je_kategorie": dict(sorted(counts.items())),
        "hinweise": list(result.warnings),
    }
    if result.date_shift_days is not None:
        if shift_given:
            out["date_shift_days"] = result.date_shift_days
        else:
            log.warning("Datumsangaben um %d Tage verschoben (nur in diesem Protokoll, nicht an das KI-Modell)",
                        result.date_shift_days)
    if with_findings:
        out["fundstellen"] = findings_in_result(result)
    return out


def findings_in_result(result: Result) -> List[Dict[str, Any]]:
    """the replacements with their kind and position in the result text (Unicode characters); the positions
    of the server refer to the text as read, so they are moved by the length changes before them. If the result
    text does not match (it should), the positions are left out."""
    items = sorted(result.findings, key=lambda f: (f.start, f.end))
    out: List[Dict[str, Any]] = []
    delta, ok, last_end = 0, bool(result.text), 0
    for f in items:
        start = f.start + delta
        end = start + len(f.replacement)
        if ok and (f.start < last_end or result.redacted[start:end] != f.replacement):
            ok = False
        out.append({"kategorie": f.group, "ersatz": f.replacement, "start": start, "ende": end})
        delta += len(f.replacement) - (f.end - f.start)
        last_end = f.end
    if not ok:
        for o in out:
            o.pop("start")
            o.pop("ende")
    return out


def _summary_text(s: Dict[str, Any]) -> str:
    return "Zusammenfassung (ohne Originalwerte):\n" + json.dumps(s, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------------------------------------- files
def _allowed_folders() -> List[Path]:
    raw = os.environ.get("LEXITANON_MCP_ORDNER", "")
    return [Path(p).expanduser().resolve() for p in raw.split(os.pathsep) if p.strip()]


def _inside(p: Path, folders: List[Path]) -> bool:
    for d in folders:
        try:
            p.relative_to(d)
            return True
        except ValueError:
            continue
    return False


def _local_path(value: str, what: str) -> Path:
    if "://" in value or value.lower().startswith(("http:", "https:", "file:")):
        raise ToolError(f"{what}: nur lokale Dateipfade, keine Adressen (URL).")
    p = Path(value).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p.resolve()


def plan_file(args: Dict[str, Any]) -> Tuple[Path, Path, str]:
    """input, output and format of datei_pseudonymisieren - with all checks before anything is sent"""
    src = _local_path(args["datei"], "datei")
    if src.suffix.lower() not in FILE_SUFFIXES:
        raise ToolError("datei: nur PDF- und Textdateien (.pdf, .txt).")
    if not src.is_file():
        raise ToolError(f"datei: {src} gibt es nicht (oder es ist keine Datei).")
    block = args.get("replacement") == "block"
    fmt = args.get("format")
    if "ausgabe" in args:
        out = _local_path(args["ausgabe"], "ausgabe")
        if out.suffix.lower() not in FILE_SUFFIXES:
            raise ToolError("ausgabe: die Endung muss .pdf oder .txt sein.")
        fmt = fmt or out.suffix.lower()[1:]
        if out.suffix.lower() != "." + fmt:
            raise ToolError(f"ausgabe: die Endung passt nicht zu format {fmt}.")
    else:
        fmt = fmt or src.suffix.lower()[1:]
        out = src.with_name(f"{src.stem}_{'geschwaerzt' if block else 'pseudonymisiert'}.{fmt}")
    if out == src or (out.exists() and src.exists() and os.path.samefile(out, src)):
        raise ToolError("ausgabe: die Eingabedatei wird nicht überschrieben - bitte einen anderen Namen wählen.")
    if out.exists() and not args.get("ueberschreiben", False):
        raise ToolError(f"ausgabe: {out} gibt es schon. Anderen Namen wählen oder ueberschreiben: true angeben.")
    if out.exists() and not out.is_file():
        raise ToolError(f"ausgabe: {out} ist keine Datei.")
    if not out.parent.is_dir():
        raise ToolError(f"ausgabe: den Ordner {out.parent} gibt es nicht.")
    folders = _allowed_folders()
    if folders:
        for what, p in (("datei", src), ("ausgabe", out)):
            if not _inside(p, folders):
                raise ToolError(f"{what}: {p} liegt außerhalb der freigegebenen Ordner (LEXITANON_MCP_ORDNER).")
    return src, out, fmt


# ---------------------------------------------------------------------------------------------- the server
class Call:
    """one running tools/call: cancellation and progress notifications"""

    def __init__(self, server: "McpServer", request_id: Any, progress_token: Any = None):
        self.server = server
        self.request_id = request_id
        self.progress_token = progress_token
        self.cancelled = threading.Event()
        self._progress = 0
        self._last = 0.0

    def check(self) -> None:
        if self.cancelled.is_set():
            raise Cancelled()

    def progress(self, message: str, force: bool = False) -> None:
        if self.progress_token is None:
            return
        now = time.monotonic()
        if not force and now - self._last < PROGRESS_EVERY:
            return
        self._last = now
        self._progress += 1
        self.server.notify("notifications/progress",
                           {"progressToken": self.progress_token, "progress": self._progress, "message": message})


class McpServer:
    def __init__(self, client: Client, out: Any, workers: int = 4):
        self.client = client
        self._out = out                 # binary stream (stdout) - protocol messages only
        self._lock = threading.Lock()
        self._calls: Dict[Any, Call] = {}
        self._calls_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tool")
        self.protocol: Optional[str] = None
        self.client_info: Dict[str, Any] = {}

    # ----------------------------------------------------------------- output
    def send(self, message: Any) -> None:
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        with self._lock:
            self._out.write(data)
            self._out.flush()

    def notify(self, method: str, params: Dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    @staticmethod
    def error(request_id: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
        err: Dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": request_id, "error": err}

    @staticmethod
    def result(request_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    # ----------------------------------------------------------------- input
    def handle_line(self, line: bytes) -> None:
        line = line.strip()
        if not line:
            return
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self.send(self.error(None, PARSE_ERROR, "Parse error"))
            return
        if isinstance(msg, list):       # JSON-RPC batch (protocol 2025-03-26 only): answered together
            if not msg:
                self.send(self.error(None, INVALID_REQUEST, "Invalid Request: empty batch"))
                return
            answers = [a for a in (self.dispatch(m, inline=True) for m in msg) if a is not None]
            if answers:
                self.send(answers)
            return
        answer = self.dispatch(msg)
        if answer is not None:
            self.send(answer)

    def dispatch(self, msg: Any, inline: bool = False) -> Optional[Dict[str, Any]]:
        """answers one message; returns the response (None for notifications, responses and tool calls that
        answer later from a worker thread)"""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            rid = msg.get("id") if isinstance(msg, dict) and isinstance(msg.get("id"), (str, int)) else None
            return self.error(rid, INVALID_REQUEST, "Invalid Request")
        method = msg.get("method")
        is_request = "id" in msg
        rid = msg.get("id")
        if method is None and is_request and ("result" in msg or "error" in msg):
            return None                 # a response to a request of ours - we send none
        if not isinstance(method, str) or (is_request and (not isinstance(rid, (str, int)) or isinstance(rid, bool))):
            return self.error(rid if isinstance(rid, (str, int)) and not isinstance(rid, bool) else None,
                              INVALID_REQUEST, "Invalid Request")
        params = msg.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return self.error(rid, INVALID_PARAMS, "Invalid params: params must be an object") if is_request else None
        if not is_request:
            self.on_notification(method, params)
            return None
        try:
            if method == "initialize":
                return self.result(rid, self.initialize(params))
            if method == "ping":
                return self.result(rid, {})
            if method == "tools/list":
                return self.result(rid, {"tools": TOOLS})
            if method == "tools/call":
                return self.tools_call(rid, params, inline)
        except _RpcError as e:
            return self.error(rid, e.code, e.message)
        except Exception:               # noqa: BLE001 - never let the loop die
            log.error("internal error in %s:\n%s", method, traceback.format_exc())
            return self.error(rid, INTERNAL_ERROR, "Internal error")
        return self.error(rid, METHOD_NOT_FOUND, f"Method not found: {method}")

    def on_notification(self, method: str, params: Dict[str, Any]) -> None:
        if method == "notifications/initialized":
            log.info("client ready (protocol %s)", self.protocol)
        elif method == "notifications/cancelled":
            with self._calls_lock:
                call = self._calls.get(params.get("requestId"))
            if call is not None:
                log.info("request %r cancelled by the client", params.get("requestId"))
                call.cancelled.set()
        else:
            log.debug("notification ignored: %s", method)

    # ----------------------------------------------------------------- lifecycle
    def initialize(self, params: Dict[str, Any]) -> Dict[str, Any]:
        wanted = params.get("protocolVersion")
        self.protocol = wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        info = params.get("clientInfo")
        self.client_info = info if isinstance(info, dict) else {}
        log.info("initialize: client %s %s, protocol %r -> %s", self.client_info.get("name", "?"),
                 self.client_info.get("version", ""), wanted, self.protocol)
        return {
            "protocolVersion": self.protocol,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "title": "LexITanon", "version": __version__},
            "instructions": INSTRUCTIONS,
        }

    # ----------------------------------------------------------------- tools
    def tools_call(self, rid: Any, params: Dict[str, Any], inline: bool) -> Optional[Dict[str, Any]]:
        name = params.get("name")
        args = params.get("arguments", {})
        if args is None:
            args = {}
        if not isinstance(name, str) or name not in _TOOLS_BY_NAME:
            raise _RpcError(INVALID_PARAMS, f"Unknown tool: {name}")
        if not isinstance(args, dict):
            raise _RpcError(INVALID_PARAMS, "Invalid params: arguments must be an object")
        meta = params.get("_meta")
        token = meta.get("progressToken") if isinstance(meta, dict) else None
        call = Call(self, rid, token)
        with self._calls_lock:
            self._calls[rid] = call
        if inline:
            return self._run(name, args, call)

        def work() -> None:
            answer = self._run(name, args, call)
            if answer is not None:
                self.send(answer)

        self._pool.submit(work)
        return None

    def _run(self, name: str, args: Dict[str, Any], call: Call) -> Optional[Dict[str, Any]]:
        started = time.monotonic()
        try:
            validate(_TOOLS_BY_NAME[name]["inputSchema"], args)
            texts, structured = getattr(self, "tool_" + name)(args, call)
            call.check()
            result: Dict[str, Any] = {"content": [{"type": "text", "text": t} for t in texts], "isError": False}
            if structured is not None and self._structured():
                result["structuredContent"] = structured
            log.info("tool %s done in %.1f s", name, time.monotonic() - started)
            return self.result(call.request_id, result)
        except Cancelled:
            log.info("tool %s cancelled", name)
            return None                 # no answer to a cancelled request
        except ToolError as e:
            return self.result(call.request_id, _tool_error(str(e)))
        except ConnectionFailed as e:
            return self.result(call.request_id, _tool_error(
                f"{e.message} Läuft der LexITanon-Server, und stimmt die Adresse (Umgebungsvariable LEXITANON_URL)?"))
        except LexITanonError as e:
            return self.result(call.request_id, _tool_error(f"LexITanon: {e}"))
        except ValueError as e:         # option checks of the client
            return self.result(call.request_id, _tool_error(f"Ungültige Angabe: {e}"))
        except OSError as e:
            return self.result(call.request_id, _tool_error(f"Dateifehler: {e.strerror or e}"
                                                            + (f" ({e.filename})" if e.filename else "")))
        except Exception:               # noqa: BLE001
            log.error("tool %s failed:\n%s", name, traceback.format_exc())
            return self.result(call.request_id, _tool_error("Interner Fehler im LexITanon-MCP-Server (Details im Protokoll)."))
        finally:
            with self._calls_lock:
                self._calls.pop(call.request_id, None)

    def _structured(self) -> bool:
        return self.protocol is not None and self.protocol >= STRUCTURED_SINCE

    def tool_pseudonymisieren_text(self, args: Dict[str, Any], call: Call) -> Tuple[List[str], Dict[str, Any]]:
        opts = _client_options(args)
        r = self.client.redact_text(args["text"], **opts)
        s = summary(r, opts["replacement"], bool(args.get("fundstellen")), "date_shift_days" in args)
        return [r.redacted, _summary_text(s)], {"text": r.redacted, **s}

    def tool_datei_pseudonymisieren(self, args: Dict[str, Any], call: Call) -> Tuple[List[str], Dict[str, Any]]:
        opts = _client_options(args)
        src, out, fmt = plan_file(args)
        call.progress(f"{src.name} wird an LexITanon übergeben", force=True)

        def on_status(st: JobStatus) -> None:
            call.check()
            where = f", Platz {st.queue_position} in der Warteschlange" if st.queue_position else ""
            call.progress(f"{src.name}: {_STATUS_DE.get(st.status, st.status)}{where}")

        tmp = out.with_name(out.name + ".lexitanon-tmp")
        with self.client.submit(src, **opts) as job:
            st = job.wait(FILE_TIMEOUT, on_status=on_status)
            call.check()
            r = job.result_json(st)
            data = job.result(fmt)
            try:                        # write the whole file or none: a temporary file, then rename
                tmp.write_bytes(data)
                os.replace(tmp, out)
            finally:
                if tmp.exists():
                    tmp.unlink()
        s = {"ausgabe": str(out), "format": fmt, **summary(r, opts["replacement"], shift_given="date_shift_days" in args)}
        if st.pages is not None:
            s["seiten"] = st.pages
        texts = [f"Ergebnis gespeichert: {out}", _summary_text(s)]
        structured = dict(s)
        if args.get("text_zurueckgeben"):
            texts.append(r.redacted)
            structured["text"] = r.redacted
        return texts, structured

    def tool_kategorien(self, args: Dict[str, Any], call: Call) -> Tuple[List[str], Dict[str, Any]]:
        st = self.client.settings()
        groups = [{"id": str(g.get("id", "")), "name": str(g.get("name", "")),
                   "beispiele": str(g.get("placeholders", "")), "standard": bool(g.get("default", True))}
                  for g in st.get("groups", []) if isinstance(g, dict)]
        rep = st.get("replacement", {}) if isinstance(st.get("replacement"), dict) else {}
        modes = [{"replacement": str(v.get("value", "")), "name": str(v.get("name", "")),
                  "beispiel": str(v.get("example", ""))} for v in rep.get("values", []) if isinstance(v, dict)]
        if not modes:
            modes = [{"replacement": "label", "name": "Pseudonymisierung", "beispiel": "[NAME]"},
                     {"replacement": "block", "name": "Schwärzung", "beispiel": "████"}]
        data = {"kategorien": groups, "ersetzung": modes}
        lines = ["Arten von Angaben (Kennung für groups: Name - Beispiele):"]
        for g in groups:
            lines.append(f"- {g['id']}: {g['name']} - {g['beispiele']}" + ("" if g["standard"] else " (standardmäßig aus)"))
        lines.append("Ersetzung (replacement): " + ", ".join(f"{m['replacement']} = {m['name']} ({m['beispiel']})" for m in modes))
        return ["\n".join(lines)], data

    def tool_server_info(self, args: Dict[str, Any], call: Call) -> Tuple[List[str], Dict[str, Any]]:
        info = self.client.info()
        model = info.get("model") if isinstance(info.get("model"), dict) else {}
        rules = info.get("rules") if isinstance(info.get("rules"), dict) else {}
        lic = info.get("license") if isinstance(info.get("license"), dict) else {}
        data: Dict[str, Any] = {
            "server": self.client.api[: -len("/api/v1")],
            "name": info.get("name"),
            "version": info.get("version"),
            "edition": info.get("edition") or lic.get("edition"),
            "modell": model.get("release"),
            "regeln": rules.get("version"),
            "lizenz": {k: lic[k] for k in ("status", "code", "message", "edition", "term_end", "valid_until")
                       if k in lic},
            "mcp_server": f"{SERVER_NAME} {__version__}",
            "protokoll": self.protocol,
        }
        limits = info.get("limits")
        if isinstance(limits, dict) and "max_upload_mb" in limits:
            data["max_upload_mb"] = limits["max_upload_mb"]
        data = {k: v for k, v in data.items() if v is not None}
        return [json.dumps(data, ensure_ascii=False, indent=1)], data

    # ----------------------------------------------------------------- loop
    def serve(self, inp: Any) -> None:
        try:
            for line in inp:
                self.handle_line(line)
        finally:
            with self._calls_lock:      # stdin closed: the client is gone - stop waiting jobs
                for call in self._calls.values():
                    call.cancelled.set()
            self._pool.shutdown(wait=True)


_STATUS_DE = {"queued": "wartet", "running": "wird bearbeitet", "done": "fertig", "failed": "fehlgeschlagen"}


class _RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _tool_error(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _server_url() -> str:
    url = os.environ.get("LEXITANON_URL") or DEFAULT_URL
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SystemExit(f"{SERVER_NAME}: LEXITANON_URL muss eine http- oder https-Adresse sein, z. B. "
                         f"http://lexitanon-server:8471 (ist: {url!r})")
    return url


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("--version", "-V"):
        print(f"{SERVER_NAME} {__version__}")
        return 0
    if argv and argv[0] in ("--help", "-h"):
        print(__doc__)
        return 0
    if argv:
        print(f"{SERVER_NAME}: unbekannter Parameter {argv[0]} (Einstellungen über Umgebungsvariablen, siehe --help)",
              file=sys.stderr)
        return 2
    level = os.environ.get("LEXITANON_MCP_LOG", "warning").upper()
    logging.basicConfig(stream=sys.stderr, level=getattr(logging, level, logging.WARNING),
                        format="%(asctime)s lexitanon-mcp %(levelname)s %(message)s")
    url = _server_url()
    out = sys.stdout.buffer
    sys.stdout = sys.stderr             # nothing else may ever write to the protocol channel
    client = Client(url)
    log.info("%s %s for %s (protocol %s)", SERVER_NAME, __version__, client.api, ", ".join(PROTOCOL_VERSIONS))
    try:
        McpServer(client, out).serve(sys.stdin.buffer)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
