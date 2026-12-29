"""Werkzeugketten: `pio` & Co. müssen in Build-Befehlen gefunden werden.

Der Fehler „/bin/bash: line 1: pio: command not found" entsteht, wenn ein
nachinstalliertes CLI nicht auf dem PATH des Build-Prozesses liegt. Dieser Test
baut mit einem Platzhalter-`pio` einen echten Lauf und prüft dabei PATH,
PYTHONPATH, PLATFORMIO_CORE_DIR und den Standard-Befehl.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "build_station"))

from app.builder import BuildManager  # noqa: E402
from app.core import DEFAULT_BUILD_COMMAND, Settings, validate_job  # noqa: E402

FAILS: list[str] = []

FAKE_PIO = """#!/bin/sh
# Platzhalter für PlatformIO: legt die erwartete Firmware ab.
mkdir -p .pio/build/esp32dev
printf 'firmware' > .pio/build/esp32dev/firmware.bin
echo "pio run ($PWD)"
"""


def check(condition: bool, message: str) -> None:
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        FAILS.append(message)


def wait_for(predicate, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        tools = tmp / "tools"
        (tools / "bin").mkdir(parents=True)
        pio = tools / "bin" / "pio"
        pio.write_text(FAKE_PIO, encoding="utf-8")
        pio.chmod(pio.stat().st_mode | stat.S_IEXEC)

        settings = Settings(
            data_dir=tmp / "data",
            output_dir=tmp / "out",
            workspace_dir=tmp / "ws",
            max_concurrent=1,
            default_timeout=60,
            default_keep_runs=2,
            port_globs=(),
            tool_paths=(str(tools),),
        )
        settings.ensure_dirs()
        manager = BuildManager(settings)

        project = tmp / "projekt"
        project.mkdir()
        (project / "platformio.ini").write_text("[env:esp32dev]\n", encoding="utf-8")

        print("[1] Standard-Befehl wird verwendet")
        job = manager.add_job(
            {
                "name": "PIO",
                "source_type": "local",
                "source_url": str(project),
                "builder": "native",
                "command": "",
            }
        )
        check(
            job.command == DEFAULT_BUILD_COMMAND,
            f"leerer Befehl → {job.command[:34]}…",
        )
        check("pio run" in job.command, "Standard baut mit pio")

        print("\n[2] Umgebung des Build-Prozesses")
        run_id = manager.start(job.id)
        run = manager.wait(run_id, timeout=60)
        env = manager._build_env(job, run, project, Path(run.run_dir) / "artifacts", {})
        check(
            env["PATH"].split(os.pathsep)[0] == str(tools / "bin"),
            "Werkzeug-bin liegt vorne im PATH",
        )
        check(
            str(tools) in env.get("PYTHONPATH", "").split(os.pathsep),
            "Werkzeug-Verzeichnis in PYTHONPATH",
        )
        check(
            env.get("PLATFORMIO_CORE_DIR", "").endswith("platformio"),
            f"PlatformIO-Cache gesetzt ({env.get('PLATFORMIO_CORE_DIR')})",
        )

        print("\n[3] Echter Lauf mit dem Standard-Befehl")
        check(run.status == "success", f"Lauf erfolgreich (ist {run.status}: {run.error})")

        out_dir = Path(run.run_dir) / "artifacts"
        artifacts = [p.name for p in out_dir.rglob("*") if p.is_file()] if out_dir.is_dir() else []
        check("firmware.bin" in artifacts, f"Firmware abgelegt ({artifacts})")

        log = manager.log_slice(run.run_id, 0)["chunk"]
        check("command not found" not in log, "kein 'command not found' im Log")
        check("pio run" in log, "pio wurde ausgeführt")

    print("\n=====================================")
    if FAILS:
        print(f"{len(FAILS)} Test(s) fehlgeschlagen:")
        for item in FAILS:
            print(" - " + item)
        return 1
    print("Alle Toolchain-Tests erfolgreich")
    return 0


if __name__ == "__main__":
    sys.exit(main())
