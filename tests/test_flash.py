"""Flashen: Port-Erkennung, Artefaktwahl, Fortschritt, Abbruch, Schutz."""

from __future__ import annotations

import json
import stat
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "build_station"))

from app.builder import BuildManager  # noqa: E402
from app.core import FlashConfig, FlashError, Job, Settings  # noqa: E402
from app.flasher import FlashManager  # noqa: E402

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


def make_settings(tmp: Path, **overrides) -> Settings:
    kwargs = {
        "data_dir": tmp / "data",
        "output_dir": tmp / "out",
        "workspace_dir": tmp / "ws",
        "flash_enabled": True,
        "port_globs": (str(tmp / "dev" / "ttyUSB*"),),
    }
    kwargs.update(overrides)
    settings = Settings(**kwargs)
    settings.ensure_dirs()
    return settings


def make_run(manager: BuildManager, job_id: str, files: dict[str, bytes]) -> str:
    run_id = "20260101-000000-test"
    art = manager.output_root() / job_id / run_id / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (art / name).write_bytes(content)
    (manager.output_root() / job_id / run_id / "meta.json").write_text(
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


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        (tmp / "dev").mkdir()
        (tmp / "dev" / "ttyUSB0").write_text("", encoding="utf-8")
        (tmp / "dev" / "ttyUSB1").write_text("", encoding="utf-8")

        settings = make_settings(tmp)
        manager = BuildManager(settings)
        flasher = FlashManager(settings, manager)

        print("\n[1] Port-Erkennung")
        ports = flasher.list_ports()
        devices = [port["device"] for port in ports]
        check(str(tmp / "dev" / "ttyUSB0") in devices, f"Gerät gefunden ({devices})")
        check(len(devices) == 2, "beide Geräte gelistet")
        check(ports[0]["label"].startswith("ttyUSB"), f"Label gesetzt ({ports[0]['label']})")

        print("\n[2] Artefakt-Auswahl")
        job = make_job(manager, {"enabled": True, "port": "auto"})
        run_id = make_run(
            manager,
            job.id,
            {"other.bin": b"x" * 10, "firmware.bin": b"y" * 4000, "notes.txt": b"text"},
        )
        flash_id = flasher.start(job, run_id)
        first = flasher.wait(flash_id, timeout=5)
        check(first is not None, "Flash-Vorgang angelegt")
        check(
            first.artifact == "firmware.bin",
            f"firmware.bin bevorzugt (gewählt: {first.artifact})",
        )
        check(first.offset == "0x0", "Standard-Offset 0x0")
        check(first.port == str(tmp / "dev" / "ttyUSB0"), "erster Port gewählt")

        print("\n[3] Schutz vor Pfad-Ausbrüchen")
        for artifact, label in (("../../etc/passwd", "Ausbruch"), ("fehlt.bin", "fehlende Datei")):
            try:
                flasher.start(job, run_id, artifact=artifact)
                check(False, f"{label} abgelehnt")
            except FlashError:
                check(True, f"{label} abgelehnt")

        (manager.output_root() / job.id / run_id / "artifacts" / "notes.txt").read_bytes()
        try:
            flasher.start(job, run_id, artifact="notes.txt")
            check(False, "falscher Dateityp abgelehnt")
        except FlashError as err:
            check("Dateityp" in str(err), f"falscher Dateityp abgelehnt ({err})")

        print("\n[4] esptool fehlt")
        missing_tool_settings = make_settings(tmp, esptool_module="gibt_es_nicht_modul")
        missing_manager = BuildManager(missing_tool_settings)
        missing_flasher = FlashManager(missing_tool_settings, missing_manager)
        missing_job = make_job(missing_manager, {"enabled": True})
        missing_run = make_run(missing_manager, missing_job.id, {"firmware.bin": b"z" * 100})
        try:
            flash_id = missing_flasher.start(missing_job, missing_run)
            result = missing_flasher.wait(flash_id, timeout=10)
            check(result.status == "failed", f"ohne esptool fehlgeschlagen (ist {result.status})")
            check("esptool" in (result.error or ""), f"klare Meldung ({result.error})")
        except FlashError as err:
            check("esptool" in str(err), f"klare Meldung ({err})")

        print("\n[5] Eigenes Flash-Kommando mit Fortschritt")
        script = tmp / "fake_flash.py"
        script.write_text(
            """import sys, time
print("esptool.py v4.7.2 –" , sys.argv[1])
for pct in (10, 50, 90, 100):
    print(f"Writing at 0x00010000... ({pct} %)")
    time.sleep(0.02)
print("Hash of data verified.")
""",
            encoding="utf-8",
        )
        custom_job = make_job(
            manager,
            {
                "enabled": True,
                "offset": "0x1000",
                "baud": 115200,
                "command": f"{sys.executable} {script} {{file}} {{port}} {{offset}} {{baud}}",
            },
            name="Custom",
        )
        custom_run = make_run(manager, custom_job.id, {"firmware.bin": b"q" * 2000})
        custom_id = flasher.start(custom_job, custom_run)
        custom = flasher.wait(custom_id, timeout=20)
        check(custom.status == "success", f"Flash success (ist {custom.status}: {custom.error})")
        check(custom.progress == 100, f"Fortschritt 100 % (ist {custom.progress})")
        log = (custom.log_path).read_text(encoding="utf-8")
        check("Hash of data verified." in log, "Log enthält Programmausgabe")
        check("0x1000" in log, "Offset im Kommando")
        check("115200" in log, "Baudrate im Kommando")

        print("\n[6] Fehlschlagendes Flash-Kommando")
        fail_job = make_job(
            manager,
            {"enabled": True, "command": "/bin/sh -c 'echo fehler && exit 4' -- {file}"},
            name="Fail",
        )
        fail_run = make_run(manager, fail_job.id, {"firmware.bin": b"f" * 10})
        fail_id = flasher.start(fail_job, fail_run)
        failed = flasher.wait(fail_id, timeout=20)
        check(failed.status == "failed", f"Status failed (ist {failed.status})")
        check("Exit-Code" in (failed.error or ""), f"Meldung nennt Exit-Code ({failed.error})")

        print("\n[7] Abbruch")
        slow_job = make_job(
            manager,
            {"enabled": True, "command": "/bin/sh -c 'sleep 30' -- {file}"},
            name="Langsam",
        )
        slow_run = make_run(manager, slow_job.id, {"firmware.bin": b"s" * 10})
        slow_id = flasher.start(slow_job, slow_run)
        check(wait_for(lambda: flasher.get(slow_id).status == "running"), "Vorgang läuft")
        check(flasher.cancel(slow_id), "Abbruch angefordert")
        cancelled = flasher.wait(slow_id, timeout=20)
        check(cancelled.status == "cancelled", f"Status cancelled (ist {cancelled.status})")

        print("\n[8] Sperren und fehlende Geräte")
        off_settings = make_settings(tmp, flash_enabled=False)
        off_manager = BuildManager(off_settings)
        off_flasher = FlashManager(off_settings, off_manager)
        off_job = Job(name="Off", source_url="/tmp/x")
        off_job.flash = FlashConfig(enabled=True)
        off_manager.jobs[off_job.id] = off_job
        off_run = make_run(off_manager, off_job.id, {"firmware.bin": b"a" * 10})
        try:
            off_flasher.start(off_job, off_run)
            check(False, "global deaktiviertes Flashen abgelehnt")
        except FlashError:
            check(True, "global deaktiviertes Flashen abgelehnt")

        no_port_settings = make_settings(tmp, port_globs=())
        no_port_manager = BuildManager(no_port_settings)
        no_port_flasher = FlashManager(no_port_settings, no_port_manager)
        no_port_job = make_job(no_port_manager, {"enabled": True})
        no_port_run = make_run(no_port_manager, no_port_job.id, {"firmware.bin": b"b" * 10})
        try:
            no_port_flasher.start(no_port_job, no_port_run)
            check(False, "fehlendes Gerät gemeldet")
        except FlashError as err:
            check("Kein serielles Gerät" in str(err), f"fehlendes Gerät gemeldet ({err})")

        print("\n[9] Auto-Flashen nach dem Build")
        auto_job = manager.add_job(
            {
                "name": "Auto",
                "source_type": "local",
                "source_url": str(tmp / "projekt"),
                "builder": "native",
                "command": 'mkdir -p "$OUT" && printf "x" > "$OUT/firmware.bin"',
                "flash": {
                    "enabled": True,
                    "auto_after_build": True,
                    "command": f"{sys.executable} {script} {{file}} {{port}}",
                },
            }
        )
        (tmp / "projekt").mkdir(exist_ok=True)
        manager.flasher = flasher
        auto_run_id = manager.start(auto_job.id)
        auto_run = manager.wait(auto_run_id, timeout=30)
        check(auto_run.status == "success", f"Build success (ist {auto_run.status}: {auto_run.error})")
        check(wait_for(lambda: manager.get_run(auto_run_id).flash_id is not None), "Flash wurde automatisch gestartet")
        flash_ref = manager.get_run(auto_run_id).flash_id
        result = flasher.wait(flash_ref, timeout=20)
        check(result is not None and result.status == "success", f"Auto-Flash success (ist {result.status if result else '?'})")

    print("\n=====================================")
    if FAILS:
        print(f"{len(FAILS)} Test(s) fehlgeschlagen:")
        for item in FAILS:
            print(" - " + item)
        return 1
    print("Alle Flash-Tests erfolgreich")
    return 0


sys.exit(main())
