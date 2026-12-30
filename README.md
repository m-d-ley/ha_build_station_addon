# Build Station – Home Assistant Add-on

![Lizenz](https://img.shields.io/badge/Lizenz-MIT-green)
![Add-on](https://img.shields.io/badge/Home%20Assistant-Add--on-41BDF5)

Ein Add-on, das Projekte aus **beliebigen Quellen** kompiliert und die fertigen **Binaries direkt
auf ein Gerät flasht** – bedienbar über eine Weboberfläche in der Home-Assistant-Seitenleiste.

Du hinterlegst einmal *woher* der Code kommt und *wie* er gebaut wird. Danach startest du Builds per
Klick oder Automation, siehst das Log live mit und flashst das Ergebnis mit einem weiteren Klick –
ohne SSH, ohne zweiten Rechner.

> Dieses Repository enthält ein **Add-on** (eigener Container, Supervisor-Integration, Ingress-UI).
> Es ist kein HACS-Paket: Installation erfolgt über den Add-on-Store.

```mermaid
flowchart LR
    A["Git-Repo<br/>Archiv<br/>lokaler Ordner"] --> B["Arbeitskopie<br/>/data/workspace"]
    B --> C{Builder}
    C -->|native| D["Toolchain im Container<br/>git · node · gcc"]
    C -->|docker| E["Container über Docker-API<br/>/src → /out"]
    D --> F["/share/build_station/<br/>job/lauf/artifacts"]
    E --> F
    F --> G{Flash}
    G -->|esptool| H["/dev/ttyUSB0<br/>/dev/ttyACM0"]
    G -->|eigener Befehl| I["avrdude, openocd, …"]
```

## Funktionen

| Bereich | Umfang |
| --- | --- |
| **Quellen** | Git (Branch/Tag, Unterverzeichnis), Archiv (zip/tar, lokal/HTTP, max. 300 MB), lokaler Ordner |
| **Builder** | `native` (Toolchain im Add-on-Container) oder `docker` (Fremdcontainer über die Docker-API) |
| **Steuerung** | Weboberfläche über Ingress: Jobs anlegen, starten, Live-Log, Abbrechen, Verlauf |
| **Ergebnis** | pro Lauf `artifacts/`, `build.log`, `meta.json` unter `/share/build_station` |
| **Werkzeuge** | PlatformIO (`pio`), git, Node.js, gcc/g++, Docker-CLI; fehlende Werkzeuge lassen sich in der Oberfläche nachinstallieren |
| **Flashen** | esptool (ESP32/ESP8266) oder frei konfigurierbarer Befehl, mit Port-Wahl, Offset, Baudrate, optionalem Erase und Fortschrittsbalken |
| **Automatik** | Flash direkt nach dem Build (pro Job oder einmalig per Klick) |
| **Aufräumen** | konfigurierbare Anzahl aufbewahrter Läufe je Job |

## Installation

1. **Einstellungen → Add-ons → Add-on Store → ⋮ → Repositories**
2. `https://github.com/m-d-ley/ha_build_station_addon` hinzufügen.
3. „Build Station“ installieren, starten und öffnen (Seitenleiste oder Add-on-Seite).

Voraussetzungen: Home Assistant OS oder Supervised (Supervisor nötig), Architektur `aarch64`,
`amd64` oder `armv7`.

## Konfiguration

| Option | Standard | Bedeutung |
| --- | --- | --- |
| `output_dir` | `/share/build_station` | Ablage der Artefakte (über Samba/Share erreichbar) |
| `workspace_dir` | `/data/workspace` | temporäre Arbeitskopien |
| `max_concurrent` | `1` | parallele Builds |
| `default_timeout` | `900` | Standard-Timeout in Sekunden |
| `keep_runs` | `5` | aufbewahrte Läufe je Job |
| `enable_native_builder` | `an` | Builder im Add-on-Container erlauben |
| `docker_bin`, `git_bin` | `docker`, `git` | abweichende Binärpfade |
| `flash_enabled` | `an` | Flashen global erlauben |
| `auto_install_flash_tools` | `an` | esptool beim Start automatisch nach `/data/pylibs` installieren, wenn es fehlt |
| `default_baud` | `460800` | Standard-Baudrate |
| `log_level` | `info` | Log-Granularität |

**Gerätezugriff:** Das Add-on deklariert `uart: true` und `usb: true`, damit
`/dev/ttyUSB*` und `/dev/ttyACM*` sichtbar sind. Ein serieller Adapter kann immer nur von **einem**
Prozess gleichzeitig genutzt werden – ein laufender esptool-Vorgang in einem anderen Tool blockiert
das Gerät.

**Docker-Builder:** benötigt `docker_api: true` (gesetzt). Der Build läuft dann in einem
Fremd-Container mit `--rm --init`, gemountetem Projekt (`/src`) und Ausgabeordner (`/out`); der
Docker-Socket wird **nicht** durchgereicht.

## Job anlegen

| Feld | Beispiel | Erklärung |
| --- | --- | --- |
| Name | `ESPHome Garage` | frei wählbar |
| Quelle | `git` | `git`, `archive` oder `local` |
| Repository | `https://github.com/owner/project.git` | bei `local` relativ zu `/config` |
| Branch/Tag | `main` | optional |
| Unterverzeichnis | `firmware` | Build-Wurzel im Projekt |
| Builder | `native` | `native` oder `docker` |
| Image | `node:20-alpine` | nur Docker |
| Befehl | `pio run && cp .pio/build/*/firmware.bin "$OUT/"` | schreibt Artefakte nach `$OUT` |
| Umgebungsvariablen | `NODE_ENV=production` | eine pro Zeile |
| Timeout / Aufbewahrung | `900` / `5` | Sekunden bzw. Anzahl Läufe |

Platzhalter: `$SRC` (Projektordner), `$OUT` (Zielordner), `$JOB_ID`, `$JOB_NAME`, `$RUN_ID`.
Im Docker-Builder sind das `/src` und `/out`.

### Beispiel-Befehle

```sh
# ESPHome-Firmware (native, esphome im Container nicht enthalten → Docker-Image nutzen)
esphome compile garage.yaml && cp .esphome/build/*/.pioenvs/*/firmware.bin "$OUT/"

# PlatformIO im Docker-Image
pio run && cp .pio/build/*/firmware.bin "$OUT/"

# Node/Web-Build
npm ci && npm run build && cp -r dist/. "$OUT/"

# Go
CGO_ENABLED=0 go build -o "$OUT/app" ./cmd/app
```

## Flashen

Pro Job lässt sich das Flashen aktivieren; die Einstellungen gelten auch für den „Flashen“-Knopf im
Verlauf:

| Feld | Standard | Bedeutung |
| --- | --- | --- |
| Flashen erlauben | aus | schaltet den Knopf für diesen Job frei |
| Automatisch nach Build | aus | flasht nach jedem erfolgreichen Build |
| Port | `auto` | erstes gefundenes Gerät oder fester Pfad `/dev/…` |
| Artefakt | `auto` | bevorzugt Dateien mit `firmware` im Namen, sonst die größte `.bin` |
| Offset | `0x0` | Vielfaches von `0x1000` |
| Baudrate | `460800` | 9600 – 2000000 |
| Vorher löschen | aus | führt zusätzlich `erase_flash` aus |
| Eigenes Kommando | leer | `{file}`, `{port}`, `{offset}`, `{baud}` werden ersetzt |

Ohne eigenes Kommando läuft `esptool --chip auto --port <port> --baud <baud> write_flash <offset>
<datei>`. Der Aufruf wird zur Laufzeit aufgelöst: zuerst `/opt/flashtools/bin/esptool` (dorthin
installiert das Image), dann ein `esptool`-Binary im PATH, zuletzt `python3 -m esptool` – letzteres nur,
wenn das Modul ein `__main__` mitbringt. Das erkannte Kommando steht in der Fußzeile der Oberfläche. Ist esptool im Image nicht verfügbar (z. B. weil die Installation fehlschlug), meldet die
Oberfläche das und du kannst ein eigenes Kommando hinterlegen, etwa für AVR:

```sh
avrdude -p atmega328p -c arduino -P {port} -U flash:w:{file}:i
```

Geflasht werden nur Dateien mit den Endungen `.bin`, `.hex`, `.uf2`, `.elf`, `.img` – und nur aus dem
Artefaktordner des jeweiligen Laufs.

## HTTP-API

Die Oberfläche nutzt dieselbe API; alles ist relativ zum Ingress-Pfad erreichbar:

| Methode | Pfad | Zweck |
| --- | --- | --- |
| GET | `/api/health` | Health-Check (Watchdog) |
| GET | `/api/jobs` | Jobs, Einstellungen, Werkzeugstatus |
| POST/PUT/DELETE | `/api/jobs[/<id>]` | Job anlegen, ändern, löschen |
| POST | `/api/jobs/<id>/run` | Build starten (`{"flash_after": true}` flasht danach) |
| GET | `/api/jobs/<id>/runs` | Verlauf |
| GET | `/api/runs/<run_id>/log?offset=N` | Log ab Offset (Polling) |
| GET | `/api/runs/<run_id>/artifacts` | Artefaktliste |
| POST | `/api/runs/<run_id>/cancel` | Build abbrechen |
| POST | `/api/runs/<run_id>/flash` | Flashen starten |
| GET | `/api/flash/ports` | serielle Geräte |
| GET | `/api/flash/<flash_id>[/log?offset=N]` | Flash-Status und Log |
| POST | `/api/flash/<flash_id>/cancel` | Flash abbrechen |
| GET | `/download/<job>/<run>/<pfad>` | Datei laden (`artifacts/…`, `build.log`, `meta.json`) |

## Ablage

```
/share/build_station/<job-id>/<lauf>/
├── artifacts/            # Build-Ergebnis (flashbar)
├── build.log             # vollständiges Build-Log
├── flash-<id>.log        # Log des Flash-Vorgangs
└── meta.json             # Status, Dauer, Job-Parameter, Dateiliste

/data/jobs.json           # Job-Definitionen (überlebt Updates)
/data/workspace/<job-id>/<lauf>/src/   # Arbeitskopie, wird aufgeräumt
```

## Entwicklung

```bash
git clone https://github.com/m-d-ley/ha_build_station_addon.git
cd build_station
python3 tests/run_all.py        # Core, Build-Engine, Flashen, HTTP-API
python3 scripts/check_metadata.py
```

Die Tests laufen **ohne** Home-Assistant und ohne Docker: Sie starten echte Prozesse, einen echten
HTTP-Server auf einem freien Port, nutzen ein Fake-Docker-CLI und Flash-Skripte. Der HTTP-Server ist
bewusst mit der Standardbibliothek gebaut (`http.server`), damit das Add-on außer `esptool`/`pyserial`
keine Laufzeit-Abhängigkeiten hat.

```
build_station/
├── config.yaml          # Add-on-Metadaten, Optionen, Schema
├── Dockerfile           # Alpine + git, node, gcc, docker-cli, esptool
├── run.sh               # startet python3 -m app.web
└── app/
    ├── core.py          # Einstellungen, Modelle, Validierung, Persistenz
    ├── runner.py        # Prozesse mit Logdatei, Timeout, Abbruch
    ├── sources.py       # git, Archiv (Datei/HTTP), lokal
    ├── builder.py       # Jobs, Läufe, Artefakte, Aufräumen
    ├── flasher.py       # esptool / eigenes Kommando, Fortschritt
    ├── web.py           # HTTP-API, Ingress-Base, statische Dateien
    └── static/          # Oberfläche (Vanilla JS, kein Build-Schritt)
```

## Basis-Image

Das Add-on basiert auf `python:3.12-slim-bookworm` (**Debian/glibc**). Das ist keine Geschmacksfrage:
PlatformIO lädt seine Toolchains (`xtensa-esp32-elf-g++`, `tool-esptool`) als glibc-Binaries herunter.
Auf Alpine (musl) fehlt deren Loader – die Shell meldet dann `not found` (Error 127), obwohl die
Dateien vorhanden sind. Alpine-Images sind kleiner, können PlatformIO aber nicht ausführen.

## Build-Befehl

Das Feld ist vorbelegt mit

```
pio run && cp .pio/build/*/firmware.bin "$OUT/"
```

und lässt sich über die Vorlagen-Knöpfe umstellen (PlatformIO, arduino-cli, CMake/Make, npm) oder
frei überschreiben. Ein leerer Befehl fällt auf diesen Standard zurück.

Verfügbare Platzhalter: `$SRC` (Projektordner), `$OUT` (Zielordner für Artefakte, im Container `/src`
und `/out`). Alles, was in `$OUT` landet, wird gespeichert und kann geflasht werden.

## Fehlersuche

**„`pio: command not found`"**

PlatformIO liegt ab 1.0.5 unter `/opt/pio` und ist als `pio` verlinkt. Fehlt es trotzdem (etwa weil der
Build kein PyPI erreicht hat), steht im Banner oben „PlatformIO fehlt“ mit einem Knopf – die
Installation landet in `/data/pylibs` und bleibt bei Updates erhalten. Beim Start versucht das Add-on
das automatisch (`auto_install_flash_tools`).

Wichtig für eigene Befehle: Das Add-on legt `/opt/flashtools/bin`, `/opt/pio/bin` und
`/data/pylibs/bin` vorne auf den `PATH` und die Verzeichnisse auf den `PYTHONPATH`. Ein Befehl wie
`pio run` funktioniert deshalb ohne Pfadangabe. Plattformen und Toolchains landen in
`/data/platformio` (`PLATFORMIO_CORE_DIR`) und werden nicht bei jedem Lauf neu geladen.

**`KeyError: 'tool-esptoolpy'` (oder ein anderer `tool-…`-Schlüssel)**

Die Platformdaten in `/data/platformio` passen nicht zur installierten PlatformIO-Version – typisch
nach einem Wechsel der Basis (Alpine → Debian) oder nach einem abgebrochenen Download. Im Banner
steht dann ein Hinweis, und zurücksetzen lässt sich der Cache an zwei Stellen: über den Knopf
**„PlatformIO-Daten zurücksetzen"** in der Karte **Wartung** am Ende der Startseite oder über
**„PlatformIO zurücksetzen"** in der Fußzeile (auch in Detail- und Log-Ansicht sichtbar). Alternativ
`POST /api/tools/platformio/reset`. Gelöscht werden nur `platforms`, `packages`, `.cache` und `lock`
innerhalb von `/data` – der nächste Build lädt sie neu (dauert einige Minuten).

**`KeyError: 'tool-esptoolpy'` in Projekt-Scripts**

Fragt ein `extra_scripts`-Script ein PlatformIO-Paket fest ab, bricht der Build, sobald die
installierte Platform den Namen nicht mehr kennt. Konkret:

| Platform-Version | Upload-Werkzeug | Toolchain |
| --- | --- | --- |
| espressif32 9.x | `tool-esptool` (`esptool`-Binary) | `toolchain-xtensa-esp-elf` |
| espressif32 7.x | `tool-esptoolpy` (`esptool.py`) | `toolchain-xtensa-esp32` |

`platform = espressif32` ohne Version zeigt auf 9.x – ein Script mit
`platform.get_package_dir("tool-esptoolpy")` scheitert dort mit `KeyError`. Zwei Auswege:

1. **Projekt anpassen** (empfohlen): beide Namen probieren und `esptool.py` bzw. das `esptool`-Binary
   verwenden – so läuft es unter 7.x und 9.x.
2. **Platform festlegen**: `platform = espressif32 @ 7.1.3` in `platformio.ini`.

Ein Zurücksetzen der PlatformIO-Daten hilft in diesem Fall **nicht** – der Cache ist in Ordnung.

**Gerät wird als „nicht beschreibbar" angezeigt**

Die Meldung nennt den Grund: „im Container nicht vorhanden" oder „keine Schreibrechte im Container".
Beides verhindert das Flashen nicht – die Auswahl ist immer möglich, und falls es doch klemmt, steht
die genaue Fehlermeldung (z. B. `could not open port … Permission denied`) im Flash-Log. Häufigste
Ursache in Home Assistant: ein anderes Add-on (ESPHome o. ä.) hält den Port bereits – serielle Geräte
lassen sich nur von einem Prozess gleichzeitig öffnen. Für Geräte, die nicht in der Liste stehen,
gibt es im Formular das Feld **„Eigener Pfad"** (`/dev/ttyUSB0`, `/dev/serial/by-id/…`).

**„esptool nicht verfügbar"**

Ab 1.0.4 installiert das Add-on esptool beim Start selbst nach, wenn es im Image fehlt. Im Log steht
dann `esptool fehlt – automatische Nachinstallation nach /data/pylibs gestartet` und kurz darauf
`esptool-Installation: success (ok)`. Danach zeigt die Fußzeile den gefundenen Pfad. Schlägt es fehl
(`installation: failed`), steht die pip-Ausgabe im Banner unter „Ausgabe der Installation" – meist
fehlt dem Container der Netzzugang zu PyPI. Abschalten lässt sich das über
`auto_install_flash_tools: false`.

Warum das nötig sein kann: Der Image-Build installiert esptool zwar nach `/opt/flashtools`, aber
dieser Schritt ist bewusst **nicht build-kritisch**. Ohne PyPI-Zugang während des Builds entsteht
eine Warnung im Build-Log (`==> WARNUNG: Flash-Werkzeuge nicht installiert` plus „pip sagt: …"), das
Image ist trotzdem lauffähig; die Nachinstallation zur Laufzeit übernimmt dann den Rest.

**„esptool nicht verfügbar" (ältere Versionen)**

Ab Version 1.0.2 liegt esptool in `/opt/flashtools` (eingebunden über `PYTHONPATH`). Die App sucht
zuerst `/opt/flashtools/bin/esptool`, dann ein `esptool`-Binary im PATH und erst zuletzt
`python3 -m esptool`. Prüfen lässt sich das an zwei Stellen: im Add-on-Log die Zeile
`Flash-Werkzeug: …` (bei Problemen `esptool NICHT gefunden`) und über `GET /api/tools` →
`esptool_detail` mit `command`, `module_found` und `existing_tool_paths`.

**Sofortlösung:** In der Fußzeile der Oberfläche steht bei fehlendem Werkzeug der Knopf
**„esptool installieren"**. Er installiert `esptool` + `pyserial` nach `/data/pylibs` (bleibt bei
Updates erhalten) und meldet das Ergebnis direkt. Das funktioniert auch dann, wenn der Image-Build
nicht durchläuft – der Container braucht nur Netzwerkzugriff.

Diagnose in drei Schritten:

1. **Zeigt die Add-on-Seite noch eine ältere Version?** Dann hat der Supervisor das Update nicht
   geladen: Einstellungen → Add-ons → Add-on Store → ⋮ → Repositories → **Neu laden**, danach das
   Add-on aktualisieren.
2. **Nach dem Update „Neu bauen" ausführen.** Ohne Rebuild läuft weiter das alte Image – inklusive der
   alten Meldung. Das Build-Log muss `Flash-Werkzeuge bereit: /opt/flashtools/…` enthalten.
3. **Der Image-Build bricht nicht mehr ab.** Der Flash-Schritt ist seit 1.0.3 unkritisch: erst
   Wheels, dann Quelltext, sonst eine Warnung im Build-Log
   (`==> WARNUNG: Flash-Werkzeuge nicht installiert`). In diesem Fall den Knopf in der Fußzeile
   benutzen oder `--build-arg INSTALL_FLASH_TOOLS=0` setzen und ein eigenes Flash-Kommando
   hinterlegen, z. B. `python3 -m esptool --port {port} --baud {baud} write_flash {offset} {file}`.

**„Kein serielles Gerät gefunden"**
`uart: true` und `usb: true` sind gesetzt; der Adapter muss beim Start des Add-ons eingesteckt sein
(sonst einmal neu starten). Prüfe im Add-on-Log die Fußzeile der Oberfläche: dort stehen die
erkannten `/dev/ttyUSB*`- bzw. `/dev/ttyACM*`-Geräte. Ein Gerät kann immer nur von einem Prozess
gleichzeitig genutzt werden – ein laufendes esptool in einem anderen Tool blockiert das Flashen.

**Flash bricht mit Exit-Code ab**
Der Offset muss ein Vielfaches von `0x1000` sein und die Datei zum Chip passen. Das vollständige
esptool-Log steht im Verlauf unter „Flashen" und als `flash-<id>.log` im Lauf-Verzeichnis.

**Build läuft, aber keine Artefakte**
Alles, was nach dem Build in `$OUT` liegt, wird übernommen. Kopiere die Datei ausdrücklich dorthin,
z. B. `cp .pio/build/*/firmware.bin "$OUT/"`.

## Sicherheit und Grenzen

- Der `native`-Builder führt Shell-Befehle **im Add-on-Container** aus, nicht auf dem Host; der
  Container hat nur Zugriff auf `/share`, `/config` (read-only) und die freigegebenen Geräte.
- Downloads und Artefakt-Pfade werden gegen das Lauf-Verzeichnis geprüft; Archiv-Einträge mit `..`
  oder absoluten Pfaden werden verworfen.
- Flashen schreibt auf ein echtes Gerät: Prüfe Offset und Datei, bevor du „automatisch nach Build“
  aktivierst – ein falscher Offset kann ein Gerät unbrauchbar machen.
- Grenzen: kein Dockerfile-Builder, keine eingebaute Zeitsteuerung (dafür aus Home Assistant
  heraus die API per `rest_command` anstoßen), kein Multi-Arch-Build einzelner Jobs.

## Lizenz

[MIT](LICENSE)
