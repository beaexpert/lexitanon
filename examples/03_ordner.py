"""Alle PDF- und Textdateien eines Ordners bearbeiten, mehrere gleichzeitig, mit Bericht (CSV).

    python 03_ordner.py eingang/ ausgang/ [--schwaerzen] [--gleichzeitig 4]

LexITanon reiht die Aufträge selbst ein; mehr gleichzeitige Aufträge als --workers des Servers
beschleunigen nichts. Ist die Warteschlange voll (HTTP 503), wartet der Client von selbst.
"""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from lexitanon import Client, LexITanonError

ap = argparse.ArgumentParser()
ap.add_argument("eingang")
ap.add_argument("ausgang")
ap.add_argument("--schwaerzen", action="store_true", help="Balken statt Platzhalter")
ap.add_argument("--gleichzeitig", type=int, default=2)
a = ap.parse_args()

lx = Client()
src, dst = Path(a.eingang), Path(a.ausgang)
dst.mkdir(parents=True, exist_ok=True)
files = sorted(p for p in src.iterdir() if p.suffix.lower() in (".pdf", ".txt"))
art = "block" if a.schwaerzen else "label"
endung = "_geschwaerzt" if a.schwaerzen else "_pseudonymisiert"


def bearbeiten(p: Path) -> dict:
    r = lx.redact_file(p, dst / f"{p.stem}{endung}.pdf", replacement=art)
    return {"datei": p.name, "angaben": len(r.findings), **r.count_by_group(), "hinweise": " | ".join(r.warnings)}


zeilen, fehler = [], 0
with ThreadPoolExecutor(max_workers=a.gleichzeitig) as pool:
    jobs = {pool.submit(bearbeiten, p): p for p in files}
    for fut in as_completed(jobs):
        try:
            z = fut.result()
            zeilen.append(z)
            print(f"ok     {z['datei']}: {z['angaben']} Angaben")
        except LexITanonError as e:
            fehler += 1
            zeilen.append({"datei": jobs[fut].name, "fehler": str(e)})
            print(f"FEHLER {jobs[fut].name}: {e}")

spalten = ["datei", "angaben"] + sorted({k for z in zeilen for k in z} - {"datei", "angaben", "hinweise", "fehler"}) + ["hinweise", "fehler"]
with open(dst / "bericht.csv", "w", newline="", encoding="utf-8-sig") as f:   # utf-8-sig: Excel erkennt die Umlaute
    w = csv.DictWriter(f, fieldnames=spalten, delimiter=";")
    w.writeheader()
    w.writerows(sorted(zeilen, key=lambda z: z["datei"]))
print(f"{len(files) - fehler} von {len(files)} Dateien bearbeitet; Bericht: {dst / 'bericht.csv'}")
