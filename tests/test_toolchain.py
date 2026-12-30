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
            platformio_core_dir=str(tmp / "data" / "pio-core"),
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
            env.get("PLATFORMIO_CORE_DIR") == str(tmp / "data" / "pio-core"),
            f"PlatformIO-Cache aus den Einstellungen ({env.get('PLATFORMIO_CORE_DIR')})",
        )

        print("\n[3] Echter Lauf mit dem Standard-Befehl")
        check(run.status == "success", f"Lauf erfolgreich (ist {run.status}: {run.error})")

        out_dir = Path(run.run_dir) / "artifacts"
        artifacts = [p.name for p in out_dir.rglob("*") if p.is_file()] if out_dir.is_dir() else []
        check("firmware.bin" in artifacts, f"Firmware abgelegt ({artifacts})")

        log = manager.log_slice(run.run_id, 0)["chunk"]
        check("command not found" not in log, "kein 'command not found' im Log")
        check("pio run" in log, "pio wurde ausgeführt")

    with tempfile.TemporaryDirectory() as tmp2_str:
        tmp2 = Path(tmp2_str)
        broken_tools = tmp2 / "tools"
        (broken_tools / "bin").mkdir(parents=True)
        broken = broken_tools / "bin" / "pio"
        broken.write_text(
            "#!/bin/sh\necho \"KeyError: 'tool-esptoolpy'\" >&2\nexit 1\n", encoding="utf-8"
        )
        broken.chmod(0o755)
        settings2 = Settings(
            data_dir=tmp2 / "data",
            output_dir=tmp2 / "out",
            workspace_dir=tmp2 / "ws",
            default_timeout=30,
            port_globs=(),
            tool_paths=(str(broken_tools),),
            platformio_core_dir=str(tmp2 / "data" / "pio-core"),
        )
        settings2.ensure_dirs()
        manager2 = BuildManager(settings2)
        project2 = tmp2 / "projekt"
        project2.mkdir()
        job2 = manager2.add_job(
            {
                "name": "Kaputt",
                "source_type": "local",
                "source_url": str(project2),
                "builder": "native",
                "command": "",
            }
        )
        run2 = manager2.wait(manager2.start(job2.id), timeout=30)
        print("\n[4] Fehlerbild KeyError nennt die Ursache")
        check(run2.status == "failed", f"Lauf schlägt fehl (ist {run2.status})")
        error2 = run2.error or ""
        check("tool-esptoolpy" in error2, f"Paketname genannt ({error2[:60]}…)")
        check("platformio.ini" in error2, "Loesung fuer das Projekt genannt")
        check("Caches hilft hier nicht" in error2, "falscher Rat (Cache) ausgeschlossen")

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
