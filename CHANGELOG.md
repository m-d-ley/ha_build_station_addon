# Changelog

Alle nennenswerten Änderungen an diesem Add-on. Format nach
[Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionierung nach
[Semantic Versioning](https://semver.org/lang/de/).

## [1.0.10] - 2026-12-30

### Behoben

- **Alle Geräte wurden als „nicht beschreibbar" angezeigt.** Die Portliste im Job-Formular kam aus
  `/api/jobs`, dort fehlte das Feld `writable`. Der Ausdruck `port.writable ? "" : " (nicht
  beschreibbar)"` stufte damit jedes Gerät als nicht beschreibbar ein – unabhängig von den echten
  Rechten. Beide Endpunkte (`/api/jobs`, `/api/flash/ports`) liefern jetzt denselben Zustand, und
  die Oberfläche warnt nur bei einer ausdrücklichen Absage.
- **Zustand statt Ja/Nein.** `device_status()` unterscheidet „im Container nicht vorhanden" und
  „keine Schreibrechte im Container"; die Auswahl bleibt in beiden Fällen möglich, der Fehler zeigt
  sich dann beim Flashen im Log.

### Hinzugefügt

- Feld **„Eigener Pfad"** neben der Portauswahl: ein Gerät, das nicht in der Liste auftaucht (z. B.
  `/dev/ttyUSB0` hinter einem Hub), lässt sich direkt eintragen.
- Tests: `device_status` (vorhanden/fehlend), Portzustand in `/api/jobs` und ein UI-Test, der
  sicherstellt, dass Geräte ohne Problem nicht mehr fälschlich markiert werden.

## [1.0.9] - 2026-12-30

### Behoben

- **Falsche Diagnose bei `KeyError: 'tool-…'`.** Der Hinweis schob es auf einen unpassenden
  PlatformIO-Cache und riet zum Zurücksetzen – das konnte nicht helfen. Tatsächlich fordert ein
  Projekt-Script ein Paket an, das die installierte Platform nicht (mehr) kennt: espressif32 9.x
  führt das Upload-Werkzeug als `tool-esptool`, 7.x als `tool-esptoolpy`. Die Fehlermeldung nennt
  jetzt den Paketnamen, den Ort (`extra_scripts`), die Lösung (beide Namen abfragen oder Platform
  pinnen) und stellt klar, dass ein Cache-Reset hier nichts ändert.
- **Versionsnummer stand seit 1.0.8 fälschlich auf 1.0.7.** Der Versionssprung war beim Bau von
  1.0.8 nicht mitgeschrieben worden; `config.yaml`, `pyproject.toml` und `VERSION` stimmen jetzt.
  Die Funktionen von 1.0.8 (Wartungskarte, korrigierte Vermerk-Erkennung) waren enthalten.

## [1.0.8] - 2026-12-30

### Behoben

- **Der Knopf „PlatformIO-Daten zurücksetzen" erschien nie.** Die Startlogik aus 1.0.7 schrieb die
  Core-Version nach `/data/platformio/.build_station_core`, bevor die Oberfläche den Zustand
  abfragte – alte Daten sahen dadurch wie passende aus. Der Vermerk wird nur noch bei leerem Cache
  geschrieben.
- **Kein fester Ort zum Zurücksetzen.** Neue Karte **Wartung** am Ende der Startseite (Version,
  Datenverzeichnis, Vermerk, Knopf) und „PlatformIO zurücksetzen" dauerhaft in der Fußzeile.

## [1.0.7] - 2026-12-30

### Behoben

- **`KeyError: 'tool-esptoolpy'`.** Die Platformdaten in `/data/platformio` stammten von einem anderen
  (älteren, noch auf Alpine gelaufenen) PlatformIO-Core als dem jetzt installierten: Die Platform
  fragt ein Paket ab, das ihre eigene Paketliste nicht kennt. Abhilfe schafft ein sauberer Cache.
  - Die PlatformIO-Version ist im Image auf `>=6.1.15,<7` begrenzt, damit Core und Platformdaten
    zusammenpassen.
  - Der Core schreibt beim Start seine Version nach `/data/platformio/.build_station_core`; weicht
    sie von der installierten ab, erscheint im Banner ein Hinweis mit dem Knopf
    **„PlatformIO-Daten zurücksetzen"** (`POST /api/tools/platformio/reset`). Gelöscht werden nur
    `platforms`, `packages`, `.cache` und `lock` – und nur innerhalb von `/data`.
  - Schlägt ein Build mit `KeyError: 'tool-…'` fehl, nennt die Fehlermeldung jetzt die Ursache und
    den Ausweg, statt nur „Exit-Code 1".

### Hinweis

- Nach dem Wechsel von Alpine auf Debian (1.0.6) sollte der PlatformIO-Cache **einmal** zurückgesetzt
  werden: Die dort liegenden Pakete wurden unter musl entpackt. Der Knopf erscheint automatisch,
  sobald `/data/platformio` Daten ohne Versionsvermerk enthält.

## [1.0.6] - 2026-12-29

### Behoben

- **PlatformIO-Builds scheiterten mit `not found` (Error 127).** Im Log standen
  `sh: xtensa-esp32-elf-g++: not found` und `sh: .../tool-esptool/esptool: not found`, obwohl die
  Pakete heruntergeladen waren. Ursache: Das Image basierte auf **Alpine (musl)**, PlatformIO liefert
  seine Toolchains aber als **glibc**-Binaries – ohne passenden Loader meldet die Shell „not found“.
  Die Basis ist jetzt `python:3.12-slim-bookworm` (Debian, glibc). git, Node.js, gcc/g++ kommen per
  apt, die Docker-CLI als statisches Binary aus `docker:27-cli`.
- **Die Oberfläche blieb beim ersten Öffnen leer** und füllte sich erst, wenn das Home-Assistant-Menü
  erneut aufgerufen wurde. Der Ingress-Rahmen ist beim ersten Aufruf oft noch nicht bereit; die
  Ansicht lädt jetzt mit Wiederholung (300 ms bis 4 s), zeigt einen Ladehinweis statt einer leeren
  Seite und fragt beim Sichtbarwerden des Tabs nach (`visibilitychange`, `pageshow`, `focus`).
  Zusätzlich: `fetch` ohne Cache, „Erneut versuchen" bei endgültigem Fehlschlag.

### Hinzugefügt

- `tests/ui_retry_check.js` + `tests/test_ui.py`: führen `app.js` in einer Minimal-DOM aus,
  lassen die ersten zwei API-Aufrufe scheitern und prüfen, dass sich die Liste danach ohne
  Nutzeraktion füllt.

### Hinweis

- Das Image wird durch Debian größer (rund 100–150 MB), dafür laufen die PlatformIO-Toolchains.
  `armv7` bleibt unterstützt (`python:3.12-slim-bookworm` gibt es für arm64, amd64 und arm/v7).

## [1.0.5] - 2026-12-29

### Behoben

- **`pio: command not found`.** PlatformIO war im Image nicht enthalten. Es wird jetzt mit
  installiert (`/opt/pio`, `pio` zusätzlich nach `/usr/local/bin` verlinkt) und ist damit sofort
  nutzbar. Schlägt die Installation fehl, lässt es sich wie esptool über den Banner nachinstallieren.
- **Der Build-Befehl war ein Pflichtfeld ohne Vorschlag.** Er ist jetzt vorbelegt
  (`pio run && cp .pio/build/*/firmware.bin "$OUT/"`) und über Vorlagen-Knöpfe
  (PlatformIO, arduino-cli, CMake/Make, npm) austauschbar. Ein leerer Befehl fällt auf den
  Standard zurück, statt mit einem Fehler abzubrechen.
- **`badge.svg` fehlte.** Die README verwies auf das Workflow-Badge eines GitHub-Repos, das es noch
  nicht gibt – im Add-on-Tab erschien ein kaputtes Bild. Der Verweis ist entfernt.

### Hinzugefügt

- Werkzeug-Verzeichnisse (`/opt/flashtools`, `/opt/pio`, `/data/pylibs`) liegen bei Builds vorne im
  `PATH` und im `PYTHONPATH`; nachinstallierte CLIs werden damit auch in `bash -lc` gefunden.
- `PLATFORMIO_CORE_DIR=/data/platformio`: Plattformen und Toolchains werden einmal geladen und
  bleiben über Neustarts und Updates erhalten.
- `tests/test_toolchain.py` baut mit einem Platzhalter-`pio` einen echten Lauf und prüft PATH,
  `PYTHONPATH`, PlatformIO-Cache, Standard-Befehl und das abgelegte `firmware.bin`.

### Geändert

- Die Nachinstallation ist jetzt für mehrere Werkzeuge ausgelegt (`/api/tools/<werkzeug>/install`):
  `esptool` und `platformio`. Beim Start werden alle fehlenden Werkzeuge automatisch nachgezogen,
  solange `auto_install_flash_tools` aktiv ist.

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
