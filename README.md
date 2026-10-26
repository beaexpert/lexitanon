# LexITanon – Python-Client und Beispiele

[LexITanon](https://lexitanon.com) pseudonymisiert und schwärzt juristische Dokumente – Urteile, Beschlüsse,
Schriftsätze – **vollständig auf Ihrem eigenen Server**, ohne Cloud. Dieses Projekt enthält eine
Python-Bibliothek für die REST-Schnittstelle von LexITanon sowie Beispiele für typische Aufgaben in der
Kanzlei-IT: einzelne Texte und PDFs, ganze Ordner, Eingangsordner für ein Dokumentenmanagementsystem und
die Überwachung des Servers.

- nur die Python-Standardbibliothek (keine weiteren Pakete), Python 3.9 oder neuer, Windows, Linux, macOS
- die Bibliothek verbindet sich ausschließlich mit Ihrem LexITanon-Server – Ihre Dokumente gehen nirgendwo
  anders hin
- die REST-Schnittstelle gehört zur **Server-Ausgabe** von LexITanon
  ([Ausgaben und Preise](https://lexitanon.com/preise/))

## Installation

```
pip install "git+https://gitlab.com/beaexpert/lexitanon.git"
```

## Schnellstart

```python
from lexitanon import Client

lx = Client("http://lexitanon-server:8471")      # oder die Umgebungsvariable LEXITANON_URL

r = lx.redact_text("Herr Max Mustermann, geboren am 3. Mai 1980, wohnt Hauptstraße 5, 10115 Berlin.")
print(r.redacted)   # Herr [NAME], geboren am [DATUM], wohnt [ANSCHRIFT], [ORT].
for f in r.findings:
    print(f.group, f.original, "->", f.replacement)

# eine PDF-Datei: einreichen, warten, Ergebnis speichern, Auftrag auf dem Server löschen
r = lx.redact_file("Urteil.pdf", "Urteil_pseudonymisiert.pdf")
print(len(r.findings), "Angaben ersetzt", r.count_by_group())

# Schwärzung (Balken) statt Platzhaltern, nur bestimmte Arten von Angaben
lx.redact_file("Urteil.pdf", "Urteil_geschwaerzt.pdf", replacement="block", groups=["personen", "orte"])
```

## Die Bibliothek im Überblick

| Aufruf | Zweck |
|---|---|
| `Client(url, timeout=120, retries=5)` | ein LexITanon-Server; `url` z. B. `http://lexitanon-server:8471` |
| `info()`, `ready()` | Version, KI-Modell, Regeln, Lizenz, Grenzen, Warteschlange; `ready()`: erreichbar und lizenziert |
| `groups()` | die Arten von Angaben: `personen`, `organisationen`, `orte`, `datum`, `aktenzeichen`, `kontakt`, `bank`, `steuerid`, `kennnummern`, `gesundheit` |
| `redact_text(text, groups=None, replacement="label")` | kurzen Text sofort bearbeiten → `Result` |
| `redact_file(datei, ausgabe=None, format="pdf", …)` | Datei (PDF oder Text) bearbeiten, Ergebnis speichern → `Result` |
| `submit(datei)` → `Job` | Datei als Auftrag einreichen (kehrt sofort zurück) |
| `Job.wait()`, `status()`, `result(format)`, `save(pfad, format)`, `delete()` | Auftrag abwarten, Ergebnis als `pdf`, `txt` oder `json` abholen, löschen; als `with`-Block wird der Auftrag am Ende gelöscht |

`replacement="label"` ist die **Pseudonymisierung** (Platzhalter wie `[NAME]`), `replacement="block"` die
**Schwärzung** (schwarze Balken). Ein `Result` enthält den bearbeiteten Text (`redacted`), den gelesenen Text
(`text`) und die Fundstellen (`findings`: Art, Position, Original, Ersatz).

Ist die Warteschlange des Servers voll (HTTP 503), wartet der Client von selbst so lange, wie der Server
angibt, und versucht es erneut.

## Fehler

Alle Fehler sind Unterklassen von `LexITanonError` mit `status` (HTTP), `code` und `message` (deutsch):

| Klasse | Bedeutung |
|---|---|
| `ConnectionFailed` | Server nicht erreichbar (Adresse, Port, Firewall) |
| `BadRequest` | z. B. unbekannte Art in `groups`, leerer Text |
| `LicenceRequired` | keine gültige Lizenz |
| `SessionOnly` | eine Desktop-Ausgabe: sie hat keine REST-Schnittstelle |
| `Forbidden` | Zugriff von einem anderen Rechner, obwohl LexITanon nur lokal freigegeben ist (`--bind`) |
| `FileTooLarge`, `UnsupportedFile`, `NoTextLayer` | Datei zu groß, kein PDF/Text, gescanntes PDF ohne Textebene |
| `Busy` | ausgelastet (nach allen Wiederholungen) |
| `NotFound`, `NotReady`, `JobFailed`, `Timeout` | Auftrag unbekannt/gelöscht, noch nicht fertig, fehlgeschlagen, zu lange |

## Kommandozeile

```
lexitanon-client --url http://lexitanon-server:8471 info
lexitanon-client text "Max Mustermann wohnt in Berlin."
lexitanon-client file Urteil.pdf -o Urteil_pseudonymisiert.pdf
lexitanon-client file Urteil.pdf --block --groups personen,orte
lexitanon-client folder eingang/ ausgang/ --workers 4
```

## Beispiele

| Datei | Inhalt |
|---|---|
| [examples/01_text.py](examples/01_text.py) | einen Text pseudonymisieren, Fundstellen anzeigen, Arten auswählen |
| [examples/02_pdf.py](examples/02_pdf.py) | eine PDF-Datei pseudonymisieren und schwärzen, Schritt für Schritt |
| [examples/03_ordner.py](examples/03_ordner.py) | einen ganzen Ordner bearbeiten, mehrere Dateien gleichzeitig, Bericht als CSV (Excel) |
| [examples/04_eingangsordner.py](examples/04_eingangsordner.py) | einen Eingangsordner überwachen (DMS, Scanner-Export) |
| [examples/05_server_pruefen.py](examples/05_server_pruefen.py) | den Server überwachen (Rückgabewerte wie bei Nagios/Icinga/Checkmk) |

`examples/Musterurteil.pdf` und `examples/beispiel.txt` sind frei erfunden.

```
export LEXITANON_URL=http://lexitanon-server:8471      # Windows: set LEXITANON_URL=...
python examples/02_pdf.py examples/Musterurteil.pdf
```

## Hinweise

- **Jedes Ergebnis prüfen:** LexITanon ist ein Hilfsmittel. Wie jedes automatische Verfahren kann es Angaben
  übersehen oder zu viel ersetzen – siehe [Benutzerhandbuch](https://lexitanon.com/handbuch/), Kapitel „Grenzen
  und Hinweise“.
- **Netzwerk:** LexITanon fragt derzeit keine Anmeldung ab und überträgt im Netzwerk unverschlüsselt (HTTP).
  Geben Sie es nur in einem vertrauenswürdigen internen Netz frei.
- **Ergebnisse** liegen nur im Arbeitsspeicher des Servers und werden gelöscht, sobald der Auftrag gelöscht
  wird (`redact_file` und `with`-Blöcke tun das), spätestens nach `--result-ttl` (Standard 15 Minuten).
- Die vollständige Beschreibung der Schnittstelle liefert der Server selbst: `GET /api/v1/openapi.json`.

## Tests

```
python -m unittest discover -s tests                                   # ohne Server (Nachbildung)
LEXITANON_URL=http://lexitanon-server:8471 python -m unittest discover -s tests   # zusätzlich gegen einen echten Server
```

## Lizenz und Kontakt

Diese Bibliothek und die Beispiele: siehe [LICENSE](LICENSE). LexITanon selbst ist eine lizenzpflichtige
Software der be next GmbH. Fragen: [lexitanon.com/kontakt](https://lexitanon.com/kontakt/)
