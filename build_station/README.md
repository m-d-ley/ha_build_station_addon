# Build Station

Kompiliert Projekte aus Git, Archiven oder lokalen Ordnern und flasht die fertigen Binaries direkt –
gesteuert über eine Weboberfläche in der Home-Assistant-Seitenleiste.

## Optionen

| Option | Standard | Bedeutung |
| --- | --- | --- |
| `output_dir` | `/share/build_station` | Ablage der Artefakte |
| `workspace_dir` | `/data/workspace` | temporäre Arbeitskopien |
| `max_concurrent` | `1` | parallele Builds |
| `default_timeout` | `900` | Timeout in Sekunden |
| `keep_runs` | `5` | aufbewahrte Läufe je Job |
| `enable_native_builder` | `an` | Builder im Container erlauben |
| `flash_enabled` | `an` | Flashen global erlauben |
| `default_baud` | `460800` | Baudrate für esptool |
| `log_level` | `info` | Log-Granularität |

## Geräte

`uart: true` und `usb: true` sind gesetzt, damit `/dev/ttyUSB*` und `/dev/ttyACM*` im Container
erscheinen. Ein serieller Adapter kann immer nur von einem Prozess gleichzeitig genutzt werden.

## Flashen

Pro Job: Port (`auto` oder `/dev/…`), Artefakt (`auto` bevorzugt `firmware*`), Offset (Vielfaches von
`0x1000`), Baudrate, optional vorher löschen und optional „automatisch nach Build“. Ohne eigenes
Kommando wird `esptool write_flash` verwendet; für andere Ziele lässt sich ein freies Kommando mit
`{file}`, `{port}`, `{offset}` und `{baud}` hinterlegen.

Geflasht werden nur `.bin`, `.hex`, `.uf2`, `.elf` und `.img` aus dem Artefaktordner des Laufs.

## Ablage

```
/share/build_station/<job>/<lauf>/artifacts/   # Ergebnis
/share/build_station/<job>/<lauf>/build.log    # Log
/data/jobs.json                                # Job-Definitionen
```

Ohne eigenes Kommando wird `esptool` aus `/opt/flashtools` verwendet (ersatzweise ein Binary im
PATH oder `python3 -m esptool`). Das erkannte Kommando steht in der Fußzeile der Oberfläche – fehlt
es, lässt es sich dort per Knopf nach `/data/pylibs` nachinstallieren.

Vollständige Anleitung, API-Übersicht, Fehlersuche und Beispielbefehle stehen in der README des
Repositories.

## Flash-Werkzeuge

esptool/pyserial liegen im Image unter `/opt/flashtools` (via `PYTHONPATH`). Fehlen sie – etwa weil
der Build kein PyPI erreicht hat – installiert das Add-on sie beim Start nach `/data/pylibs` nach
(Option `auto_install_flash_tools`, Standard `an`) oder über den Knopf im Banner. Der Build bricht
deshalb nie an diesem Schritt ab; im Build-Log steht dann eine Warnung samt pip-Ausgabe.

## PlatformIO

`pio` liegt unter `/opt/pio` (verlinkt nach `/usr/local/bin/pio`). Plattformen und Toolchains werden
in `/data/platformio` zwischengespeichert (`PLATFORMIO_CORE_DIR`). Fehlt `pio`, lässt es sich im
Banner der Oberfläche nachinstallieren; beim Start passiert das automatisch. Die Verzeichnisse
`/opt/flashtools/bin`, `/opt/pio/bin` und `/data/pylibs/bin` liegen bei Builds vorne im `PATH`.
