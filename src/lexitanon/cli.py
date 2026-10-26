"""Command line: ``lexitanon-client`` (or ``python -m lexitanon``).

    lexitanon-client info
    lexitanon-client text "Max Mustermann wohnt in Berlin."
    lexitanon-client file Urteil.pdf -o Urteil_pseudonymisiert.pdf [--block] [--groups personen,orte]
    lexitanon-client folder eingang/ ausgang/ [--block] [--workers 4]

The server: ``--url`` or the environment variable ``LEXITANON_URL`` (default http://127.0.0.1:8471).
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import List, Optional

from . import __version__
from .client import Client
from .errors import LexITanonError

SUFFIXES = {".pdf", ".txt"}


def _groups(value: Optional[str]) -> Optional[List[str]]:
    return [g.strip() for g in value.split(",") if g.strip()] if value else None


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="lexitanon-client", description="LexITanon: Dokumente pseudonymisieren oder schwärzen")
    ap.add_argument("--url", help="LexITanon-Server, z. B. http://lexitanon-server:8471 (sonst LEXITANON_URL)")
    ap.add_argument("--version", action="version", version=f"lexitanon-client {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="Version, KI-Modell, Lizenz und Grenzen des Servers")
    sub.add_parser("groups", help="die Arten von Angaben (für --groups)")
    for name, helptext in (("text", "einen kurzen Text bearbeiten"), ("file", "eine Datei (PDF oder Text) bearbeiten"),
                           ("folder", "alle PDF- und Textdateien eines Ordners bearbeiten")):
        p = sub.add_parser(name, help=helptext)
        if name == "text":
            p.add_argument("text", help="der Text (oder - für die Standardeingabe)")
        elif name == "file":
            p.add_argument("file")
            p.add_argument("-o", "--output", help="Ergebnisdatei (Standard: <Name>_pseudonymisiert.pdf bzw. _geschwaerzt)")
            p.add_argument("--txt", action="store_true", help="Ergebnis als Text statt PDF")
            p.add_argument("--json", action="store_true", help="Fundstellen als JSON ausgeben")
        else:
            p.add_argument("input")
            p.add_argument("output")
            p.add_argument("--workers", type=int, default=2, help="gleichzeitige Aufträge (Standard 2)")
            p.add_argument("--txt", action="store_true", help="Ergebnisse als Text statt PDF")
        p.add_argument("--block", action="store_true", help="Schwärzung (Balken) statt Pseudonymisierung ([NAME])")
        p.add_argument("--groups", help="nur diese Arten von Angaben, z. B. personen,orte (siehe: groups)")
    a = ap.parse_args(argv)
    lx = Client(a.url)
    try:
        if a.cmd == "info":
            print(json.dumps(lx.info(), ensure_ascii=False, indent=2))
        elif a.cmd == "groups":
            for g in lx.groups():
                print(f"{g.id:15s} {g.name}  {g.placeholders}")
        elif a.cmd == "text":
            text = sys.stdin.read() if a.text == "-" else a.text
            print(lx.redact_text(text, _groups(a.groups), "block" if a.block else "label").redacted)
        elif a.cmd == "file":
            return _file(lx, a)
        else:
            return _folder(lx, a)
    except LexITanonError as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 1
    return 0


def _output_name(src: Path, block: bool, txt: bool) -> str:
    return f"{src.stem}_{'geschwaerzt' if block else 'pseudonymisiert'}.{'txt' if txt else 'pdf'}"


def _file(lx: Client, a: argparse.Namespace) -> int:
    src = Path(a.file)
    out = Path(a.output) if a.output else src.with_name(_output_name(src, a.block, a.txt))
    r = lx.redact_file(src, out, "txt" if a.txt else "pdf", _groups(a.groups), "block" if a.block else "label")
    if a.json:
        print(json.dumps([f.__dict__ for f in r.findings], ensure_ascii=False, indent=2))
    else:
        counts = ", ".join(f"{k}: {v}" for k, v in sorted(r.count_by_group().items()))
        print(f"{out}  ({len(r.findings)} Angaben ersetzt{': ' + counts if counts else ''})")
    return 0


def _folder(lx: Client, a: argparse.Namespace) -> int:
    src, dst = Path(a.input), Path(a.output)
    dst.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in src.iterdir() if p.is_file() and p.suffix.lower() in SUFFIXES)
    if not files:
        print(f"Keine PDF- oder Textdateien in {src}", file=sys.stderr)
        return 1
    failed = 0

    def one(p: Path) -> str:
        out = dst / _output_name(p, a.block, a.txt)
        r = lx.redact_file(p, out, "txt" if a.txt else "pdf", _groups(a.groups), "block" if a.block else "label")
        return f"{p.name} -> {out.name} ({len(r.findings)} Angaben)"

    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
        futures = {pool.submit(one, p): p for p in files}
        for fut in as_completed(futures):
            try:
                print(fut.result())
            except LexITanonError as e:
                failed += 1
                print(f"{futures[fut].name}: FEHLER {e}", file=sys.stderr)
    print(f"{len(files) - failed} von {len(files)} Dateien bearbeitet")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
