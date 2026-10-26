"""Einen kurzen Text pseudonymisieren und die Fundstellen anzeigen.

    LEXITANON_URL=http://lexitanon-server:8471 python 01_text.py
"""
from pathlib import Path

from lexitanon import Client

lx = Client()   # Adresse aus LEXITANON_URL, sonst http://127.0.0.1:8471
text = (Path(__file__).parent / "beispiel.txt").read_text(encoding="utf-8")

r = lx.redact_text(text)                       # Pseudonymisierung: [NAME], [DATUM], ...
print(r.redacted)
print()
for f in r.findings:
    print(f"{f.group:15s} {f.original!r:45s} -> {f.replacement}")
print()
print("je Art:", r.count_by_group())

# Nur bestimmte Arten von Angaben, und als Schwärzung (Balken) statt Platzhaltern:
print(lx.redact_text(text, groups=["personen", "bank"], replacement="block").redacted)

# Welche Arten gibt es?  personen, organisationen, orte, datum, aktenzeichen, kontakt, bank, ...
for g in lx.groups():
    print(f"{g.id:15s} {g.name}  {g.placeholders}")
