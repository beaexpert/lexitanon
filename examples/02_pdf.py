"""Eine PDF-Datei pseudonymisieren und schwärzen - je ein neues PDF.

    python 02_pdf.py [Urteil.pdf]
"""
import sys
from pathlib import Path

from lexitanon import Client, LexITanonError, NoTextLayer

src = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "Musterurteil.pdf")
lx = Client()

try:
    # einreichen, warten, Ergebnis speichern, Auftrag auf dem Server löschen - in einem Schritt
    r = lx.redact_file(src, src.with_name(src.stem + "_pseudonymisiert.pdf"))
    print(f"{len(r.findings)} Angaben ersetzt: {r.count_by_group()}")

    lx.redact_file(src, src.with_name(src.stem + "_geschwaerzt.pdf"), replacement="block")

    # dasselbe Schritt für Schritt (z. B. um mehrere Formate abzuholen):
    with lx.submit(src) as job:            # am Ende des with-Blocks wird der Auftrag gelöscht
        status = job.wait(timeout=600)
        print(f"Auftrag {job.id}: {status.status}, {status.seconds} s, {status.pages} Seiten")
        job.save(src.with_name(src.stem + "_pseudonymisiert.txt"), "txt")
except NoTextLayer:
    print("Das PDF ist ein Scan ohne Textebene - bitte vorher mit einem OCR-Programm durchsuchbar machen.")
except LexITanonError as e:
    print(f"Fehler: {e}")
