"""Eingangsordner überwachen (z. B. für ein Dokumentenmanagementsystem oder einen Scanner-Export).

    python 04_eingangsordner.py /daten/lexitanon      # legt eingang/, ausgang/, erledigt/, fehler/ an

Neue PDF- und Textdateien in eingang/ werden pseudonymisiert; das Ergebnis kommt nach ausgang/, das
Original nach erledigt/, Dateien, die nicht bearbeitet werden konnten, nach fehler/ (mit .fehler.txt).
Eine Datei wird erst bearbeitet, wenn sie sich 5 Sekunden nicht mehr verändert hat (fertig kopiert).
Beenden mit Strg+C.
"""
import shutil
import sys
import time
from pathlib import Path

from lexitanon import Busy, ConnectionFailed, Client, LexITanonError

basis = Path(sys.argv[1] if len(sys.argv) > 1 else "lexitanon-ordner")
eingang, ausgang, erledigt, fehler = (basis / n for n in ("eingang", "ausgang", "erledigt", "fehler"))
for d in (eingang, ausgang, erledigt, fehler):
    d.mkdir(parents=True, exist_ok=True)

lx = Client()
gesehen: dict = {}
print(f"Überwache {eingang} (Strg+C beendet)")
while True:
    try:
        for p in sorted(eingang.iterdir()):
            if not p.is_file() or p.suffix.lower() not in (".pdf", ".txt"):
                continue
            st = (p.stat().st_size, p.stat().st_mtime)
            if gesehen.get(p) != st:          # noch nicht fertig kopiert
                gesehen[p] = st
                continue
            if time.time() - st[1] < 5:
                continue
            try:
                r = lx.redact_file(p, ausgang / f"{p.stem}_pseudonymisiert.pdf")
                shutil.move(str(p), erledigt / p.name)
                print(f"ok     {p.name}: {len(r.findings)} Angaben")
            except (ConnectionFailed, Busy) as e:
                print(f"später erneut: {p.name} ({e})")   # Server nicht erreichbar oder ausgelastet
                break
            except LexITanonError as e:
                shutil.move(str(p), fehler / p.name)
                (fehler / (p.name + ".fehler.txt")).write_text(str(e), encoding="utf-8")
                print(f"FEHLER {p.name}: {e}")
            gesehen.pop(p, None)
        time.sleep(2)
    except KeyboardInterrupt:
        break
