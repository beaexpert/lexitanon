#!/usr/bin/env python3
"""LexITanon aus einem eigenen Skript nutzen - ein Beispiel in einer Datei, nur mit der Standardbibliothek.

Pseudonymisiert PDF- und Textdateien mit dem installierten LexITanon. Die Originale bleiben unverändert;
das Ergebnis liegt daneben (Urteil.pdf -> Urteil_pseudonymisiert.pdf). Die Dokumente verlassen Ihren
Rechner nicht: das Skript spricht nur mit LexITanon auf diesem Rechner (oder Ihrem LexITanon Server).

    python3 lexitanon_skript.py Urteil.pdf Schriftsatz.txt     Dateien pseudonymisieren
    python3 lexitanon_skript.py --schwaerzen Urteil.pdf         schwärzen statt pseudonymisieren
    python3 lexitanon_skript.py --text "Herr Max Muster aus Köln ..."
    python3 lexitanon_skript.py --trennen                       die Verbindung wieder lösen

LexITanon Desktop (ab 0.6.1 für Mac): beim ersten Start fragt das Skript LexITanon nach einer Verbindung.
LexITanon öffnet das Fenster "Add-ins" und zeigt einen 6-stelligen Code - stimmt er mit dem Code im Terminal
überein, bestätigen Sie dort. Der Schlüssel wird danach nur für Ihr Benutzerkonto gespeichert
(~/.lexitanon-skript/). In LexITanon erscheint das Skript als "Skript"; dort können Sie es jederzeit trennen.

LexITanon Server: --url http://lexitanon-server:8471 (oder die Umgebungsvariable LEXITANON_URL); der Server
braucht keine Verbindungsbestätigung.

Python 3.9 oder neuer. MIT-Lizenz, (c) be next GmbH - https://lexitanon.com
"""
import argparse
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

DESKTOP_URL = "http://127.0.0.1:8470"   # LexITanon Desktop (Fenster und Schnittstelle auf demselben Port)
KEY_DIR = Path.home() / ".lexitanon-skript"


class LexITanonFehler(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


# ---------------------------------------------------------------------- die Schnittstelle (REST, JSON)

class LexITanon:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.key = self._read_key()

    # der Schlüssel für diese Adresse - nur für Ihr Benutzerkonto lesbar
    def _key_file(self) -> Path:
        u = urllib.parse.urlsplit(self.url)
        return KEY_DIR / f"{u.hostname}_{u.port or 80}.key"

    def _read_key(self) -> str:
        try:
            return self._key_file().read_text().strip()
        except OSError:
            return ""

    def _save_key(self, key: str) -> None:
        KEY_DIR.mkdir(mode=0o700, exist_ok=True)
        f = self._key_file()
        f.touch(mode=0o600, exist_ok=True)
        f.write_text(key)
        self.key = key

    def forget_key(self) -> bool:
        try:
            self._key_file().unlink()
            return True
        except OSError:
            return False

    def request(self, method: str, path: str, body: bytes = None, ctype: str = None) -> bytes:
        headers = {"Accept": "application/json"}
        if ctype:
            headers["Content-Type"] = ctype
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        for attempt in range(6):
            req = urllib.request.Request(self.url + "/api/v1" + path, data=body, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code in (429, 503) and attempt < 5:   # LexITanon ist gerade beschäftigt: kurz warten
                    time.sleep(float(e.headers.get("Retry-After") or 2 ** attempt))
                    continue
                try:
                    err = json.loads(e.read())["error"]
                    raise LexITanonFehler(e.code, err.get("code", ""), err.get("message", str(e))) from None
                except (ValueError, KeyError, TypeError):
                    raise LexITanonFehler(e.code, "", f"HTTP {e.code}") from None
            except (urllib.error.URLError, OSError) as e:
                raise LexITanonFehler(0, "unreachable", f"LexITanon ist unter {self.url} nicht erreichbar "
                                                        f"({getattr(e, 'reason', e)}). Läuft LexITanon?") from None
        raise LexITanonFehler(503, "busy", "LexITanon ist zu lange beschäftigt.")

    def get_json(self, path: str, method: str = "GET", payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        raw = self.request(method, path, body, "application/json" if body else None)
        return json.loads(raw) if raw else {}

    # ------------------------------------------------------------------ verbinden

    def connect(self) -> dict:
        """prüft die Verbindung; der Desktop ohne (gültigen) Schlüssel: einmal verbinden lassen"""
        try:
            return self.get_json("/info")
        except LexITanonFehler as e:
            if e.status != 401 or e.code not in ("session", "addin_key"):
                raise
        self.key = ""
        self._save_key(self.pair())
        return self.get_json("/info")

    def pair(self) -> str:
        try:
            p = self.get_json("/pair", "POST", {"kind": "script"})
        except LexITanonFehler as e:
            if e.status in (400, 404, 405) or e.code == "session":
                raise LexITanonFehler(e.status, "not_supported", "Diese Version von LexITanon kann noch keine "
                                      "Skripte verbinden (LexITanon Desktop ab 0.6.1 für Mac).") from None
            raise
        code = p["code"]
        print(f"\nLexITanon fragt nach einer Verbindung für dieses Skript. Code: {code[:3]} {code[3:]}")
        print("Bitte im Fenster \"Add-ins\" von LexITanon prüfen, ob der Code übereinstimmt, und bestätigen.")
        webbrowser.open(self.url + p.get("confirm_url", "/#pair"))
        until = time.monotonic() + p.get("expires_in", 300) + 5
        while time.monotonic() < until:
            try:
                r = self.get_json("/pair/" + p["pair_id"])
            except LexITanonFehler as e:
                if e.status == 404:
                    break   # abgelaufen
                raise
            if r.get("status") == "confirmed" and r.get("key"):
                print("Verbunden.\n")
                return r["key"]
            if r.get("status") == "refused":
                raise LexITanonFehler(403, "refused", "Die Verbindung wurde in LexITanon abgelehnt.")
            time.sleep(1.5)
        raise LexITanonFehler(408, "expired", "Die Verbindungsanfrage ist abgelaufen (5 Minuten). Bitte erneut starten.")

    # ------------------------------------------------------------------ Text und Dateien

    def text(self, text: str, replacement: str) -> dict:
        return self.get_json("/redact-text", "POST", {"text": text, "replacement": replacement})

    def file(self, src: Path, replacement: str) -> Path:
        data = src.read_bytes()
        is_pdf = data[:5] == b"%PDF-"
        boundary = "lexitanon-" + secrets.token_hex(12)
        name = urllib.parse.quote(src.name)
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                f'Content-Type: {"application/pdf" if is_pdf else "text/plain"}\r\n\r\n').encode() + data + b"\r\n"
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="options"\r\n\r\n'
                 + json.dumps({"replacement": replacement}) + f"\r\n--{boundary}--\r\n").encode()
        job = json.loads(self.request("POST", "/jobs", body, f"multipart/form-data; boundary={boundary}"))["job_id"]
        try:
            while True:   # warten, bis LexITanon fertig ist
                st = self.get_json(f"/jobs/{job}")
                if st["status"] == "done":
                    break
                if st["status"] == "failed":
                    e = st.get("error") or {}
                    raise LexITanonFehler(int(e.get("status", 0) or 0), e.get("code", ""),
                                          e.get("message", "Die Verarbeitung ist fehlgeschlagen."))
                time.sleep(1)
            fmt = "pdf" if is_pdf else "txt"
            word = "pseudonymisiert" if replacement == "label" else "geschwaerzt"
            out = free_name(src.with_name(f"{src.stem}_{word}.{fmt}"))
            out.write_bytes(self.request("GET", f"/jobs/{job}/result?format={fmt}"))
            found = json.loads(self.request("GET", f"/jobs/{job}/result?format=json")).get("findings", [])
            print(f"  {src.name} -> {out.name} ({len(found)} Angaben ersetzt)")
            return out
        finally:
            try:
                self.request("DELETE", f"/jobs/{job}")   # den Auftrag in LexITanon nicht liegen lassen
            except LexITanonFehler:
                pass


def free_name(p: Path) -> Path:
    """nie überschreiben: Urteil_pseudonymisiert.pdf, Urteil_pseudonymisiert_2.pdf, ..."""
    n, cand = 1, p
    while cand.exists():
        n += 1
        cand = p.with_name(f"{p.stem}_{n}{p.suffix}")
    return cand


# ---------------------------------------------------------------------- Aufruf

def main() -> int:
    ap = argparse.ArgumentParser(description="Dokumente mit dem installierten LexITanon pseudonymisieren.")
    ap.add_argument("dateien", nargs="*", type=Path, help="PDF- oder Textdateien")
    ap.add_argument("--text", help="einen kurzen Text pseudonymisieren und ausgeben")
    ap.add_argument("--schwaerzen", action="store_true", help="schwärzen (█████) statt Platzhalter ([NAME])")
    ap.add_argument("--url", default=os.environ.get("LEXITANON_URL", DESKTOP_URL),
                    help=f"LexITanon (Standard: {DESKTOP_URL}, Desktop auf diesem Rechner)")
    ap.add_argument("--trennen", action="store_true", help="den gespeicherten Schlüssel für diese Adresse löschen")
    a = ap.parse_args()

    lx = LexITanon(a.url)
    if a.trennen:
        print("Schlüssel gelöscht. Bitte das Skript auch in LexITanon unter \"Add-ins\" trennen."
              if lx.forget_key() else "Für diese Adresse ist kein Schlüssel gespeichert.")
        return 0
    if not a.dateien and a.text is None:
        ap.print_help()
        return 2
    replacement = "block" if a.schwaerzen else "label"
    try:
        info = lx.connect()
        print(f"LexITanon {info.get('edition', '').capitalize()} {info.get('version', '')} unter {lx.url}")
        if a.text is not None:
            print(lx.text(a.text, replacement)["redacted"])
        failed = 0
        for f in a.dateien:
            try:
                lx.file(f, replacement)
            except (LexITanonFehler, OSError) as e:
                failed += 1
                print(f"  {f.name}: {e}")
        return 1 if failed else 0
    except LexITanonFehler as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
