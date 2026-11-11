# Änderungen

## 0.2.0 (2026-11-11)

- Neu: MCP-Server `lexitanon-mcp` (auch `lexitanon`, `uvx lexitanon` oder `python -m lexitanon.mcp`) für KI-Assistenten wie Claude Desktop, andere
  MCP-Programme und eigene Agenten: Werkzeuge `pseudonymisieren_text`, `datei_pseudonymisieren`, `kategorien` und
  `server_info`. Model Context Protocol über stdio (Protokollversionen 2024-11-05 bis 2025-11-25), nur die
  Python-Standardbibliothek. Originalwerte gehen nie an den KI-Assistenten zurück; die Eingabedatei wird nie
  überschrieben; `LEXITANON_MCP_ORDNER` beschränkt den Zugriff auf bestimmte Ordner. Siehe README, „KI-Assistenten
  anbinden (MCP)“.
- `Client.redact_text`, `submit` und `redact_file`: neue Optionen `numbering` (nummerierte Platzhalter),
  `dates` (`replace`, `keep`, `month`, `shift`) und `date_shift_days` (LexITanon 0.5 oder neuer);
  `Result.date_shift_days`, `JobStatus.warnings` und `JobStatus.date_shift_days`.
- `Job.wait(on_status=...)`: wird bei jeder Statusabfrage aufgerufen (z. B. für eine Fortschrittsanzeige).

## 0.1.0 (2026-10-26)

- Erste Fassung: `Client` für die REST-Schnittstelle von LexITanon 0.2 (Server-Ausgabe) - Texte, Dateien als
  Aufträge, Ergebnisse als PDF, Text oder JSON, Fehlerklassen, automatisches Warten bei voller Warteschlange.
- Kommandozeile `lexitanon-client` (info, groups, text, file, folder).
- Beispiele: Text, PDF, Ordner mit CSV-Bericht, Eingangsordner, Serverüberwachung.
