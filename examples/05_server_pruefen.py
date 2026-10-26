"""LexITanon überwachen: Version, KI-Modell, Lizenz, Warteschlange - mit Rückgabewert für
Überwachungsprogramme (0 = in Ordnung, 1 = Warnung, 2 = Fehler, wie bei Nagios/Icinga/Checkmk).

    python 05_server_pruefen.py
"""
import sys
from datetime import datetime, timezone

from lexitanon import Client, LexITanonError

try:
    info = Client(timeout=10).info()
except LexITanonError as e:
    print(f"KRITISCH - LexITanon nicht erreichbar: {e}")
    sys.exit(2)

lic = info.get("license", {})
queue, limits = info.get("queue", {}), info.get("limits", {})
text = (f"LexITanon {info.get('version')} ({info.get('edition')}), KI-Modell {info.get('model', {}).get('release')}, "
        f"Regeln {info.get('rules', {}).get('version')}; Warteschlange {queue.get('queued', 0)}/{limits.get('queue_size', '?')}, "
        f"in Bearbeitung {queue.get('running', 0)}")

if lic.get("status") not in ("valid", "not_checked"):
    print(f"KRITISCH - Lizenz: {lic.get('message') or lic.get('code')}; {text}")
    sys.exit(2)
warnungen = []
if lic.get("valid_until"):   # ohne erfolgreiche Lizenzprüfung nutzbar bis ...
    rest = datetime.fromisoformat(lic["valid_until"].replace("Z", "+00:00")) - datetime.now(timezone.utc)
    if rest.days < 7:
        warnungen.append(f"Lizenzprüfung seit Längerem erfolglos - ohne Prüfung nutzbar noch {rest.days} Tage")
if lic.get("update"):
    warnungen.append(f"neue Version {lic['update'].get('version')} verfügbar")
if limits.get("queue_size") and queue.get("queued", 0) > 0.8 * limits["queue_size"]:
    warnungen.append("Warteschlange fast voll")
if warnungen:
    print(f"WARNUNG - {'; '.join(warnungen)}; {text}")
    sys.exit(1)
print(f"OK - {text}; Lizenz gültig bis {lic.get('term_end', '-')}")
