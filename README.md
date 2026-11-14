# LexITanon aus eigenen Skripten nutzen

[LexITanon](https://lexitanon.com) pseudonymisiert und schwärzt juristische Dokumente - Urteile, Beschlüsse,
Schriftsätze - **vollständig auf Ihrem eigenen Rechner oder Server**, ohne Cloud. Dieses Projekt zeigt in
einer einzigen Python-Datei, wie ein eigenes Skript LexITanon nutzt: Dateien hineingeben, das
pseudonymisierte Ergebnis neben dem Original speichern.

- eine Datei, [`lexitanon_skript.py`](lexitanon_skript.py), nur die Python-Standardbibliothek, Python 3.9
  oder neuer
- das Skript spricht ausschließlich mit LexITanon auf Ihrem Rechner (oder Ihrem LexITanon Server); Ihre
  Dokumente gehen nirgendwo anders hin
- die Originale bleiben unverändert, nichts wird überschrieben

## Voraussetzungen

| LexITanon | Verbindung |
|---|---|
| **Desktop für Mac ab 0.6.1** | Das Skript verbindet sich wie ein Add-in: einmal den Code in LexITanon bestätigen |
| **Server** (alle Plattformen) | Über die REST-Schnittstelle des Servers, ohne Bestätigung |

Desktop für Windows und Linux: Skripte folgen mit einer späteren Version. Bis dahin nutzen Sie dort die
Server-Ausgabe ([Ausgaben und Preise](https://lexitanon.com/preise/)).

## So geht's

```
python3 lexitanon_skript.py Urteil.pdf Schriftsatz.txt
```

Beim ersten Start fragt das Skript LexITanon nach einer Verbindung:

```
LexITanon fragt nach einer Verbindung für dieses Skript. Code: 482 913
Bitte im Fenster "Add-ins" von LexITanon prüfen, ob der Code übereinstimmt, und bestätigen.
Verbunden.

LexITanon Desktop 0.6.1 unter http://127.0.0.1:8470
  Urteil.pdf -> Urteil_pseudonymisiert.pdf (37 Angaben ersetzt)
  Schriftsatz.txt -> Schriftsatz_pseudonymisiert.txt (12 Angaben ersetzt)
```

LexITanon zeigt dasselbe Code-Paar im Fenster "Add-ins"; stimmen die Ziffern überein, klicken Sie auf
"Verbinden". Der Schlüssel wird danach nur für Ihr Benutzerkonto gespeichert (`~/.lexitanon-skript/`); ab
dem zweiten Start läuft das Skript ohne Rückfrage. In LexITanon erscheint es als "Skript" und lässt sich dort
jederzeit trennen.

Weitere Aufrufe:

```
python3 lexitanon_skript.py --schwaerzen Urteil.pdf                schwärzen statt Platzhalter
python3 lexitanon_skript.py --text "Herr Max Muster aus Köln ..."  einen Text pseudonymisieren
python3 lexitanon_skript.py --url http://lexitanon-server:8471 Akte/*.pdf    LexITanon Server
python3 lexitanon_skript.py --trennen                              den gespeicherten Schlüssel löschen
```

## Was das Skript zeigt

Die Datei ist bewusst kurz und kommentiert, als Vorlage für eigene Abläufe in der Kanzlei-IT:

1. **Verbinden**: `GET /api/v1/info`; der Desktop antwortet ohne Schlüssel mit 401, dann
   `POST /api/v1/pair {"kind": "script"}` und `GET /api/v1/pair/{id}`, bis der Code bestätigt ist
2. **Text**: `POST /api/v1/redact-text`
3. **Dateien**: `POST /api/v1/jobs` (PDF oder Text), `GET /api/v1/jobs/{id}` bis fertig, das Ergebnis mit
   `GET /api/v1/jobs/{id}/result?format=pdf|txt|json`, danach `DELETE /api/v1/jobs/{id}`

Die vollständige Beschreibung der Schnittstelle liefert LexITanon selbst unter `/api/v1/openapi.json`.

## Mehr

- **Python-Bibliothek und KI-Assistenten (MCP)**: `pip install lexitanon` - die Bibliothek für die
  Server-Schnittstelle und der MCP-Server für KI-Assistenten:
  [gitlab.com/lexitanon/lexitanon-mcp](https://gitlab.com/lexitanon/lexitanon-mcp)
- **Add-ins** für Visual Studio Code, Chrome, Edge, Firefox und Safari:
  [gitlab.com/lexitanon/lexitanon-addins](https://gitlab.com/lexitanon/lexitanon-addins),
  [lexitanon.com/add-ins](https://lexitanon.com/add-ins/)
- **Ebenfalls von be next GmbH**: die [beA.expert API](https://gitlab.com/beaexpert) für das besondere
  elektronische Anwaltspostfach - Nachrichten abrufen, Anhänge mit LexITanon pseudonymisieren, dann mit
  KI weiterarbeiten.

MIT-Lizenz, (c) be next GmbH - [lexitanon.com](https://lexitanon.com)
