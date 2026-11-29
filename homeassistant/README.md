# Angebots-Check für die Einkaufsliste

Prüft die offenen Artikel der Google-Tasks-Liste `todo.einkauf` über Marktguru (inoffizielle API, PLZ 71032)
auf Prospekt-Angebote bei **REWE, Lidl, Aldi, Marktkauf, dm, Edeka und Netto** (Liste in der Automations-Variable `haendler`) und zeigt sie im Dashboard
„Haussteuerung“ → Tab **Info** unter der Einkaufsliste.

## Bereits in Home Assistant angelegt
- Automation `automation.einkaufsliste_angebote_prufen` (täglich 06:15, bei Listenänderung nach 2 min, bei HA-Start)
- Dashboard-Karte „Angebote“ (Markdown) im Tab Info

## Einmalig von Hand (File-Editor-App)
1. `scripts/marktguru_angebote.py` → nach `/config/scripts/marktguru_angebote.py`
2. `packages/angebote_einkaufsliste.yaml` → nach `/config/packages/angebote_einkaufsliste.yaml`
3. In `/config/configuration.yaml` Packages aktivieren (falls noch nicht da). Gibt es schon einen
   `homeassistant:`-Block, nur die `packages:`-Zeile darunter einfügen – den Block nicht doppeln:
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```
4. Einstellungen → System → Neu starten (Konfiguration prüfen lassen, dann Neustart).
   Der Neustart löst die Automation automatisch einmal aus.

## Grenzen
- Marktguru ist inoffiziell. Der API-Key wird automatisch von der Webseite gelesen und in
  `/config/scripts/.marktguru_key` zwischengespeichert. Ändert Marktguru die Seite, steht der Fehler in der Karte.
- „Prospekt“ = Artikel steht im Prospekt, aber ohne Streichpreis. Nur mit Streichpreis wird ein Rabatt in % gezeigt.
- Treffer werden per Wortsuche gefiltert: „Butter“ kann auch „Butterkekse“ treffen. Präzise Listeneinträge helfen.
