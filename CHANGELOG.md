# Changelog

Alle nennenswerten Änderungen an diesem Add-on. Format nach
[Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionierung nach
[Semantic Versioning](https://semver.org/lang/de/).

## [1.0.4] - 2026-12-29

### Behoben

- **esptool blieb trotz 1.0.3 unauffindbar.** Das Log zeigt, dass der Build die Warnung genommen
  hat: pip erreichte im Build kein PyPI. Der Build ist damit korrekt durchgelaufen – aber das
  Werkzeug fehlte weiter, und der Knopf in der Fußzeile war auf dem Telefon kaum zu finden.
- **Das Add-on installiert esptool jetzt beim Start selbst nach**, wenn es fehlt (Ziel
  `/data/pylibs`, bleibt bei Updates erhalten). Neue Option `auto_install_flash_tools` (Standard
  `an`) schaltet das ab. Läuft eine Installation, erkennt die Oberfläche sie beim Laden und pollt
  automatisch weiter.
- **`ConnectionResetError`-Tracebacks im Log entfernt.** Der Ingress-Proxy schließt Keep-alive-
  Verbindungen; der `http.server` protokollierte das als Ausnahme. Verbindungsabbrüche werden nun
  still beendet – die Meldungen waren unkritisch, verdeckten aber echte Fehler.
- **Der Build nennt die Ursache.** Die pip-Ausgabe wird pro Versuch in eine Datei geschrieben und
  bei Fehlschlag auszugsweise ausgegeben („pip sagt: …"). Bisher war nur die Warnung zu sehen.

### Geändert

- Der Installationsknopf steht jetzt im Banner oben (statt nur in der Fußzeile), mit Fortschritt,
  Fehlertext und aufklappbarer pip-Ausgabe.
- Ohne Netzzugang bricht die Nachinstallation jetzt nach rund einer Minute ab (`--timeout 20`,
  `--retries 2`) statt bis zu zehn Minuten zu warten.

## ## [1.0.3] - 2026-12-29

### Behoben

- **Der Image-Build konnte weiterhin abbrechen.** Der Flash-Schritt war in 1.0.2 als harter Fehler
  ausgelegt (`set -e` + `cargo`/`rust` als Build-Abhängigkeit + Importprüfung). Fehlte eines davon,
  scheiterte der Build und der Supervisor ließ das alte Image weiterlaufen – die Meldung blieb
  unverändert. Der Schritt ist jetzt bewusst **nicht build-kritisch**: erst Wheels
  (`--only-binary=:all:`), dann Quelltext, sonst eine Warnung. `cargo`/`rust` entfallen komplett.
- `mkdir -p /opt/flashtools` vor der Installation, damit `--target` nicht ins Leere läuft.

### Hinzugefügt

- `tests/test_dockerfile.py`: extrahiert den RUN-Block aus dem Dockerfile und führt ihn mit Fake-
  `apk`/`pip3` aus – prüft alle Pfade (Wheels, Quelltext, beide Fehlschläge, Notausgang) und dass der
  Exit-Code immer 0 ist.
- Die Nachinstallation aus der Oberfläche versucht ebenfalls erst Wheels, dann Quelltext und meldet,
  welcher Weg funktioniert hat (`mode: wheels|source`).

## [1.0.2] - 2026-12-25

### Behoben

- **esptool war trotz Installation nicht auffindbar.** Zwei Ursachen: Die Installation nach
  `site-packages` scheiterte je nach Architektur am PEP-668-Schutz, und die Erkennung fragte nur das
  Python-Modul ab – eine reine CLI-Installation galt dadurch als „fehlt". Jetzt installiert das Image
  nach `/opt/flashtools` (per `ENV PYTHONPATH` eingebunden) und die Erkennung prüft zuerst
  `/opt/flashtools/bin`, dann den PATH und erst zuletzt `python3 -m esptool`.
- Der Modulaufruf wird nur noch genutzt, wenn das Modul tatsächlich ein `__main__` mitbringt – vorher
  konnte `python -m esptool` mit „No module named esptool.__main__" scheitern.
- Der fragile Prüfschritt `python3 -m esptool --help` im Dockerfile ist entfallen; er konnte den
  Image-Build abbrechen, obwohl esptool korrekt installiert war. Die Verifikation prüft jetzt den
  Import des installierten Pakets.

### Hinzugefügt

- **esptool aus der Oberfläche nachinstallierbar:** Knopf in der Fußzeile (nur sichtbar, wenn das
  Werkzeug fehlt) startet `pip --target /data/pylibs` im Hintergrund, zeigt Fortschritt und Ergebnis
  und erkennt das Werkzeug sofort – ohne Rebuild des Images. Die Installation überlebt Updates, weil
  `/data` persistent ist.

### Geändert

- Build-Argument `INSTALL_FLASH_TOOLS=0` als dokumentierter Notausgang, falls die Installation im
  Build scheitert.
- Dockerfile nutzt `set -x`; das Build-Log zeigt damit jeden Installationsschritt.
- `/api/tools` liefert `esptool_detail` (Kommando, Modulstatus, vorhandene Werkzeugpfade, Python-
  Version, `PYTHONPATH`); beim Start loggt das Add-on `Flash-Werkzeug: …`.
- Oberflächenhinweis verweist auf die Logzeile statt nur „neu bauen".

### Geändert (Projekt)

- Repository und Maintainer umbenannt: `m-d-ley/ha_build_station_addon`, Maintainer `m-d-ley`
  (`repository.yaml`, Add-on-`config.yaml`, README-Badges, `pyproject.toml`).

### Tests

- Neu: CLI-Vorrang aus `flash_tool_paths`, Modul-Fallback nur mit `__main__`, Diagnose-Ausgabe,
  `flash_tool_paths` aus Optionen und Umgebungsvariablen.

## [1.0.1] - 2026-12-25

### Behoben

- **Flashen meldete „esptool ist nicht installiert".** Das Dockerfile hat einen fehlgeschlagenen
  `pip`-Schritt bisher stillschweigend übersprungen (`|| …`) und damit ein Image ohne
  Flash-Werkzeug ausgeliefert. Jetzt bricht der Image-Build ab, wenn `esptool`/`pyserial` nicht
  importierbar sind – ein sichtbarer Build-Fehler statt einer stillen Lücke.
- Zusätzliche Verifikation über `python3 -m esptool --help`, damit auch der von der App genutzte
  Modulaufruf geprüft ist (nicht nur der Import).
- `cargo`/`rust` als temporäre Build-Abhängigkeit ergänzt und nach der Installation wieder entfernt:
  nötig, wenn für eine Architektur (z. B. armv7) kein `cryptography`-Wheel existiert und aus dem
  Quelltext gebaut werden muss.

### Geändert

- **esptool-Aufruf wird zur Laufzeit aufgelöst:** bevorzugt `python -m esptool`, sonst ein
  `esptool`/`esptool.py`-Binary im PATH. Das deckt Installationen ab, bei denen nur das CLI-Skript
  vorhanden ist.
- Die Oberfläche zeigt das erkannte Kommando in der Fußzeile (`esptool …`) statt nur „ok/fehlt".
- Die Fehlermeldung nennt den konkreten Lösungsweg: Add-on neu bauen/aktualisieren oder ein eigenes
  Flash-Kommando im Job hinterlegen.
- README um einen Abschnitt zur Fehlersuche ergänzt.

### Tests

- Neu: Auflösung Modul vs. CLI, Flashen über die CLI mit `erase_flash` + `write_flash`,
  Argumentprüfung (Chip, Offset, Artefakt) und Fortschrittsauswertung.
- Flash-Testsuite nutzt jetzt je Abschnitt ein eigenes, isoliertes Verzeichnis (kein geteilter
  Zustand mehr).

## [1.0.0] - 2026-12-24

Erste Veröffentlichung: Build-Engine (Git/Archiv/lokal), Builder `native` und `docker`,
Weboberfläche über Ingress, Flash-Option (esptool oder eigenes Kommando), Offline-Test-Suite.
