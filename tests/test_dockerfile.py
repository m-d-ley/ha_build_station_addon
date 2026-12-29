"""Stellt sicher, dass der Flash-Schritt im Dockerfile den Build nie abbricht.

Der RUN-Block wird aus dem Dockerfile extrahiert und mit Fake-`apk`/`pip3`
ausgeführt – so lässt sich die Shell-Logik ohne Docker prüfen.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "build_station" / "Dockerfile"

FAILS: list[str] = []

FAKE_APK = """#!/bin/sh
echo "fake-apk $*" >&2
exit 0
"""

FAKE_PIP = """#!/bin/sh
case "$*" in
  *--only-binary=:all:*) result="$FAKE_PIP_WHEELS" ;;
  *) result="$FAKE_PIP_SOURCE" ;;
esac
echo "fake-pip called: $*" >> "$FAKE_PIP_LOG"
if [ "$result" = "ok" ]; then
  echo "fake-pip: erfolgreich"
  exit 0
fi
echo "fake-pip: fehlgeschlagen" >&2
exit 1
"""


def check(condition: bool, message: str) -> None:
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        FAILS.append(message)


def flash_run_script(target: str) -> str:
    """RUN-Block des Flash-Schritts als Shell-Skript zurückgeben."""
    lines = DOCKERFILE.read_text(encoding="utf-8").splitlines()
    start = next(
        index for index, line in enumerate(lines) if line.startswith("RUN set -eux;")
    )
    collected = []
    index = start
    while index < len(lines):
        line = lines[index]
        collected.append(line)
        if not line.rstrip().endswith("\\"):
            break
        index += 1

    raw = "\n".join(collected)
    script = raw[len("RUN ") :]
    script = script.replace("\\\n", " ")
    return (
        script.replace("/opt/flashtools", target)
        .replace("/opt/pio", target + "-pio")
        .replace("/usr/local/bin", target + "-bin")
    )


def run_case(
    script: str, *, wheels: str, source: str, install: str = "1"
) -> tuple[int, str, str]:
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        for name, content in (("apk", FAKE_APK), ("pip3", FAKE_PIP)):
            path = bin_dir / name
            path.write_text(content, encoding="utf-8")
            path.chmod(0o755)
        pip_log = tmp / "pip.log"
        target = tmp / "flashtools"

        env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "FAKE_PIP_WHEELS": wheels,
            "FAKE_PIP_SOURCE": source,
            "FAKE_PIP_LOG": str(pip_log),
            "INSTALL_FLASH_TOOLS": install,
        }
        result = subprocess.run(
            ["/bin/sh", "-c", flash_run_script(str(target))],
            capture_output=True,
            text=True,
            env=env,
        )
        log = pip_log.read_text(encoding="utf-8") if pip_log.is_file() else ""
        return result.returncode, (result.stdout + result.stderr), log


def main() -> int:
    print("[1] Dockerfile-Struktur")
    text = DOCKERFILE.read_text(encoding="utf-8")
    check("RUN set -eux;" in text, "Flash-Schritt mit set -eux vorhanden")
    check(
        ".flash-build-deps" not in text,
        "keine rust/cargo-Build-Abhängigkeiten mehr (war Abbruchursache)",
    )
    check("ARG INSTALL_FLASH_TOOLS=1" in text, "Notausgang dokumentiert")
    check("--only-binary=:all:" in text, "Wheels werden zuerst versucht")
    check("platformio" in text, "PlatformIO wird mitinstalliert")
    check("ln -sf" in text, "pio wird auf den PATH verlinkt")
    check("PLATFORMIO_CORE_DIR" in text, "PlatformIO-Cache liegt auf /data")
    check(
        'platformio>=6.1.15,<7' in text,
        "PlatformIO-Version begrenzt (Core-Daten bleiben kompatibel)",
    )
    check("slim-bookworm" in text, "Debian/glibc als Basis (PlatformIO-Toolchains)")
    check("PYTHONPATH=/opt/flashtools" in text, "PYTHONPATH gesetzt")

    print("\n[2] Erfolgsfall: Wheels verfügbar")
    code, output, log = run_case("", wheels="ok", source="ok")
    check(code == 0, f"Exit-Code 0 (ist {code})")
    check("installiert (Wheels)" in output, "Wheel-Installation gemeldet")
    check("--only-binary=:all:" in log, "erster Versuch nutzt nur Wheels")
    check(log.count("--only-binary=:all:") == 2, "beide Werkzeuge nur über Wheels")

    print("\n[3] Fallback: Quelltext")
    code, output, log = run_case("", wheels="fail", source="ok")
    check(code == 0, f"Exit-Code 0 (ist {code})")
    check("installiert (Quelltext)" in output, "Quelltext-Installation gemeldet")
    check(log.count("fake-pip called") == 4, "Quelltext-Fallback für beide Werkzeuge")

    print("\n[4] Beide Versuche scheitern – Build darf NICHT abbrechen")
    code, output, log = run_case("", wheels="fail", source="fail")
    check(code == 0, f"Exit-Code 0 trotz Fehlschlag (ist {code})")
    check("WARNUNG" in output, "Warnung im Log")
    check("pip sagt" in output, "pip-Ausgabe wird ausgegeben")
    check(
        output.count("fake-pip: fehlgeschlagen") >= 2,
        "beide Fehlversuche mit Ursache zitiert",
    )
    check("Nachinstallation" in output, "Lösungsweg genannt")
    check("NICHT importierbar" in output, "Prüfschritt ist nicht fatal")

    print("\n[5] Notausgang INSTALL_FLASH_TOOLS=0")
    code, output, log = run_case("", wheels="ok", source="ok", install="0")
    check(code == 0, f"Exit-Code 0 (ist {code})")
    check("uebersprungen" in output, "Hinweis auf Überspringen")
    check(log == "", "pip wurde nicht aufgerufen")

    print("\n[6] Zielfpad wird verwendet")
    code, output, _ = run_case("", wheels="ok", source="ok")
    check("/tmp/" in output or "flashtools" in output, "Pfadersetzung aktiv")
    check("mkdir" in output, "Zielverzeichnis wird angelegt")

    print("\n=====================================")
    if FAILS:
        print(f"{len(FAILS)} Test(s) fehlgeschlagen:")
        for item in FAILS:
            print(" - " + item)
        return 1
    print("Alle Dockerfile-Tests erfolgreich")
    return 0


sys.exit(main())
