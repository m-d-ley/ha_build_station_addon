# Changelog

Alle nennenswerten Änderungen an diesem Add-on. Format nach
[Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionierung nach
[Semantic Versioning](https://semver.org/lang/de/).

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
