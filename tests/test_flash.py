"""Flashen: Port-Erkennung, Artefaktwahl, Fortschritt, Abbruch, Schutz, esptool-Fallback."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "build_station"))

from app.builder import BuildManager  # noqa: E402
from app.core import FlashConfig, FlashError, Job, Settings  # noqa: E402
from app.flasher import FlashManager, esptool_diagnostics, resolve_esptool  # noqa: E402

FAILS: list[str] = []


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


def make_env(root: Path, name: str, *, devices: bool = True, **overrides):
    """Eigenes, isoliertes Umfeld je Testabschnitt."""
    base = root / name
    (base / "dev").mkdir(parents=True, exist_ok=True)
    if devices:
        (base / "dev" / "ttyUSB0").write_text("", encoding="utf-8")
        (base / "dev" / "ttyUSB1").write_text("", encoding="utf-8")

    kwargs = {
        "data_dir": base / "data",
        "output_dir": base / "out",
        "workspace_dir": base / "ws",
        "flash_enabled": True,
        "port_globs": (str(base / "dev" / "ttyUSB*"),),
    }
    kwargs.update(overrides)
    settings = Settings(**kwargs)
    settings.ensure_dirs()
    manager = BuildManager(settings)
    flasher = FlashManager(settings, manager)
    return base, settings, manager, flasher


def make_run(manager: BuildManager, job, files: dict[str, bytes]) -> str:
    run_id = "20260101-000000-test"
    art = manager.output_root() / job.id / run_id / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (art / name).write_bytes(content)
    (manager.output_root() / job.id / run_id / "meta.json").write_text(
        json.dumps({"status": "success", "run_id": run_id}), encoding="utf-8"
    )
    return run_id


def make_job(manager: BuildManager, flash: dict, name: str = "Flash"):
    return manager.add_job(
        {
            "name": name,
            "source_type": "local",
            "source_url": "/tmp/x",
            "builder": "native",
            "command": "true",
            "flash": flash,
        }
    )


def write_cli(path: Path, log: Path | None = None) -> Path:
    """Fake-esptool im PATH; schreibt seine Argumente zeilenweise in ``log``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

target = os.environ.get("FAKE_ESPTOOL_LOG")
if target:
    with Path(target).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(sys.argv[1:]) + "\\n")
print("esptool.py v4.7.2")
print("Writing at 0x00010000... (100 %)")
print("Hash of data verified.")
""",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)

        print("\n[1] Port-Erkennung")
        base, settings, manager, flasher = make_env(tmp, "ports")
        ports = flasher.list_ports()
        devices = [port["device"] for port in ports]
        check(str(base / "dev" / "ttyUSB0") in devices, f"Gerät gefunden ({devices})")
        check(len(devices) == 2, "beide Geräte gelistet")
        check(ports[0]["label"].startswith("ttyUSB"), f"Label gesetzt ({ports[0]['label']})")

        print("\n[2] Artefakt-Auswahl und Startwerte")
        base, settings, manager, flasher = make_env(tmp, "artifact")
        job = make_job(manager, {"enabled": True, "port": "auto"})
        run_id = make_run(
            manager,
            job,
            {"other.bin": b"x" * 10, "firmware.bin": b"y" * 4000, "notes.txt": b"text"},
        )
        flash_id = flasher.start(job, run_id)
        first = flasher.wait(flash_id, timeout=10)
        check(first is not None, "Flash-Vorgang angelegt")
        check(first.artifact == "firmware.bin", f"firmware.bin bevorzugt ({first.artifact})")
        check(first.offset == "0x0", "Standard-Offset 0x0")
        check(first.port == str(base / "dev" / "ttyUSB0"), "erster Port gewählt")

        print("\n[3] Schutz vor Pfad-Ausbrüchen und falschen Typen")
        for artifact, label in (("../../etc/passwd", "Ausbruch"), ("fehlt.bin", "fehlende Datei")):
            try:
                flasher.start(job, run_id, artifact=artifact)
                check(False, f"{label} abgelehnt")
            except FlashError:
                check(True, f"{label} abgelehnt")
        try:
            flasher.start(job, run_id, artifact="notes.txt")
            check(False, "falscher Dateityp abgelehnt")
        except FlashError as err:
            check("Dateityp" in str(err), f"falscher Dateityp abgelehnt ({err})")

        print("\n[4] Ohne esptool und ohne CLI")
        base, settings, manager, flasher = make_env(tmp, "no-tool", esptool_module="gibt_es_nicht")
        job = make_job(manager, {"enabled": True})
        run_id = make_run(manager, job, {"firmware.bin": b"z" * 100})
        flash_id = flasher.start(job, run_id)
        result = flasher.wait(flash_id, timeout=10)
        check(result.status == "failed", f"Vorgang scheitert (ist {result.status})")
        check("esptool" in (result.error or ""), f"klare Meldung ({result.error})")
        check("eigenes Flash-Kommando" in (result.error or ""), "Lösungsweg genannt")

        print("\n[5] Eigenes Flash-Kommando mit Fortschritt")
        base, settings, manager, flasher = make_env(tmp, "custom")
        script = base / "fake_flash.py"
        script.write_text(
            """import sys, time
print("esptool.py v4.7.2 –", sys.argv[1])
for pct in (10, 50, 90, 100):
    print(f"Writing at 0x00010000... ({pct} %)")
    time.sleep(0.02)
print("Hash of data verified.")
""",
            encoding="utf-8",
        )
        job = make_job(
            manager,
            {
                "enabled": True,
                "offset": "0x1000",
                "baud": 115200,
                "command": f"{sys.executable} {script} {{file}} {{port}} {{offset}} {{baud}}",
            },
            name="Custom",
        )
        run_id = make_run(manager, job, {"firmware.bin": b"q" * 2000})
        flash_id = flasher.start(job, run_id)
        result = flasher.wait(flash_id, timeout=20)
        check(result.status == "success", f"Flash success (ist {result.status}: {result.error})")
        check(result.progress == 100, f"Fortschritt 100 % (ist {result.progress})")
        log = result.log_path.read_text(encoding="utf-8")
        check("Hash of data verified." in log, "Log enthält Programmausgabe")
        check("0x1000" in log, "Offset im Kommando")
        check("115200" in log, "Baudrate im Kommando")

        print("\n[6] Fehlschlagendes Flash-Kommando")
        base, settings, manager, flasher = make_env(tmp, "failing")
        job = make_job(
            manager,
            {"enabled": True, "command": "/bin/sh -c 'echo fehler && exit 4' -- {file}"},
            name="Fail",
        )
        run_id = make_run(manager, job, {"firmware.bin": b"f" * 10})
        result = flasher.wait(flasher.start(job, run_id), timeout=20)
        check(result.status == "failed", f"Status failed (ist {result.status})")
        check("Exit-Code" in (result.error or ""), f"Meldung nennt Exit-Code ({result.error})")

        print("\n[7] Abbruch")
        base, settings, manager, flasher = make_env(tmp, "cancel")
        job = make_job(
            manager,
            {"enabled": True, "command": "/bin/sh -c 'sleep 30' -- {file}"},
            name="Langsam",
        )
        run_id = make_run(manager, job, {"firmware.bin": b"s" * 10})
        flash_id = flasher.start(job, run_id)
        check(wait_for(lambda: flasher.get(flash_id).status == "running"), "Vorgang läuft")
        check(flasher.cancel(flash_id), "Abbruch angefordert")
        result = flasher.wait(flash_id, timeout=20)
        check(result.status == "cancelled", f"Status cancelled (ist {result.status})")

        print("\n[8] Sperren und fehlende Geräte")
        base, settings, manager, flasher = make_env(tmp, "locked", flash_enabled=False)
        job = Job(name="Off", source_url="/tmp/x")
        job.flash = FlashConfig(enabled=True)
        manager.jobs[job.id] = job
        run_id = make_run(manager, job, {"firmware.bin": b"a" * 10})
        try:
            flasher.start(job, run_id)
            check(False, "global deaktiviertes Flashen abgelehnt")
        except FlashError:
            check(True, "global deaktiviertes Flashen abgelehnt")

        base, settings, manager, flasher = make_env(tmp, "no-ports", devices=False, port_globs=())
        job = make_job(manager, {"enabled": True})
        run_id = make_run(manager, job, {"firmware.bin": b"b" * 10})
        try:
            flasher.start(job, run_id)
            check(False, "fehlendes Gerät gemeldet")
        except FlashError as err:
            check("Kein serielles Gerät" in str(err), f"fehlendes Gerät gemeldet ({err})")

        print("\n[9] Auto-Flashen nach dem Build")
        base, settings, manager, flasher = make_env(tmp, "auto")
        project = base / "projekt"
        project.mkdir()
        script = base / "fake_flash.py"
        script.write_text(
            'print("esptool.py v4.7.2")\nprint("Writing at 0x00010000... (100 %)")\n',
            encoding="utf-8",
        )
        manager.flasher = flasher
        job = manager.add_job(
            {
                "name": "Auto",
                "source_type": "local",
                "source_url": str(project),
                "builder": "native",
                "command": 'mkdir -p "$OUT" && printf "x" > "$OUT/firmware.bin"',
                "flash": {
                    "enabled": True,
                    "auto_after_build": True,
                    "command": f"{sys.executable} {script} {{file}} {{port}}",
                },
            }
        )
        run_id = manager.start(job.id)
        run = manager.wait(run_id, timeout=30)
        check(run.status == "success", f"Build success (ist {run.status}: {run.error})")
        check(wait_for(lambda: manager.get_run(run_id).flash_id is not None), "Flash automatisch gestartet")
        result = flasher.wait(manager.get_run(run_id).flash_id, timeout=20)
        check(result is not None and result.status == "success", f"Auto-Flash success ({result.status if result else '?'})")

        print("\n[10] esptool-Aufruf auflösen")
        base, settings, manager, flasher = make_env(tmp, "resolve")

        tool_root = base / "flashtools"
        (tool_root / "bin").mkdir(parents=True)
        tool_cli = write_cli(tool_root / "bin" / "esptool")

        def settings_for(**overrides):
            kwargs = {
                "data_dir": base / "data",
                "output_dir": base / "out",
                "workspace_dir": base / "ws",
                "flash_tool_paths": (),
                "esptool_module": "gibt_es_nicht",
            }
            kwargs.update(overrides)
            return Settings(**kwargs)

        check(
            resolve_esptool(settings_for(flash_tool_paths=(str(tool_root),))) == [str(tool_cli)],
            "CLI aus flash_tool_paths hat Vorrang",
        )
        check(
            resolve_esptool(settings_for(esptool_module="unittest"))
            == [sys.executable, "-m", "unittest"],
            "Modul mit __main__ wird per -m genutzt",
        )
        check(
            resolve_esptool(settings_for(esptool_module="json")) is None,
            "Modul ohne __main__ ergibt None (kein kaputter -m-Aufruf)",
        )
        check(resolve_esptool(settings_for()) is None, "ohne Modul und CLI: None")

        diagnostics = esptool_diagnostics(settings_for(esptool_module="gibt_es_nicht"))
        check(diagnostics["command"] is None, "Diagnose meldet fehlendes Werkzeug")
        check(diagnostics["module_found"] is False, "Diagnose enthält Modulstatus")

        print("\n[11] Flashen über esptool-CLI inklusive Erase")
        path_dir = base / "bin"
        path_cli = write_cli(path_dir / "esptool")
        log_file = base / "args.jsonl"
        os.environ["FAKE_ESPTOOL_LOG"] = str(log_file)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{path_dir}{os.pathsep}{old_path}"
        try:
            check(
                resolve_esptool(settings_for()) == [str(path_cli)],
                "CLI im PATH wird gefunden",
            )

            job = make_job(
                manager,
                {"enabled": True, "offset": "0x1000", "baud": 115200, "erase": True},
                name="CLI",
            )
            run_id = make_run(manager, job, {"firmware.bin": b"c" * 900})
            result = flasher.wait(flasher.start(job, run_id), timeout=20)

            check(result.status == "success", f"CLI-Flash erfolgreich (ist {result.status}: {result.error})")
            calls = [
                json.loads(line)
                for line in log_file.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            check(len(calls) == 2, f"zwei Aufrufe wegen Erase (sind {len(calls)})")
            check("erase_flash" in calls[0], "erster Aufruf löscht den Flash")
            write_args = calls[1]
            check("write_flash" in write_args, "zweiter Aufruf schreibt")
            check("0x1000" in write_args, "Offset übergeben")
            check(any(arg.endswith("firmware.bin") for arg in write_args), "Artefakt übergeben")
            check(
                "--chip" in write_args and write_args[write_args.index("--chip") + 1] == "auto",
                "Chip automatisch",
            )
        finally:
            os.environ["PATH"] = old_path
            os.environ.pop("FAKE_ESPTOOL_LOG", None)

    print("\n[11] Gerätezustand")
    from app.flasher import device_status

    with tempfile.TemporaryDirectory() as dev_tmp:
        existing = Path(dev_tmp) / "ttyUSB0"
        existing.write_text("", encoding="utf-8")
        state_ok = device_status(str(existing))
        check(state_ok["exists"] and state_ok["writable"], "vorhandene Datei ist schreibbar")
        check(state_ok["problem"] is None, "kein Problem gemeldet")

        missing = device_status(str(Path(dev_tmp) / "gibt-es-nicht"))
        check(missing["exists"] is False, "fehlendes Gerät erkannt")
        check(
            missing["problem"] == "im Container nicht vorhanden",
            f"Grund genannt ({missing['problem']})",
        )

    print("\n=====================================")
    if FAILS:
        print(f"{len(FAILS)} Test(s) fehlgeschlagen:")
        for item in FAILS:
            print(" - " + item)
        return 1
    print("Alle Flash-Tests erfolgreich")
    return 0


sys.exit(main())
