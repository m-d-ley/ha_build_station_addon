"""Konfiguration, Validierung und Persistenz."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "build_station"))

from app.core import (  # noqa: E402
    FlashConfig,
    Job,
    JobStore,
    Settings,
    ValidationError,
    load_settings,
    normalize_offset,
    parse_progress,
    safe_join,
    safe_relpath,
    validate_job,
)

FAILS: list[str] = []


def check(condition: bool, message: str) -> None:
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        FAILS.append(message)


def base_job(**overrides):
    data = {
        "name": "Test",
        "source_type": "local",
        "source_url": "/tmp/projekt",
        "builder": "native",
        "command": 'echo ok',
    }
    data.update(overrides)
    return data


def main() -> int:
    print("\n[1] Einstellungen aus options.json")
    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp) / "data"
        data_dir.mkdir()
        (data_dir / "options.json").write_text(
            json.dumps(
                {
                    "max_concurrent": 3,
                    "output_dir": str(Path(tmp) / "out"),
                    "keep_runs": 7,
                    "port_globs": "/dev/ttyUSB*,/dev/ttyACM*",
                }
            ),
            encoding="utf-8",
        )
        settings = load_settings(data_dir)
        check(settings.max_concurrent == 3, "max_concurrent übernommen")
        check(settings.output_dir == Path(tmp) / "out", "output_dir übernommen")
        check(settings.workspace_dir == data_dir / "workspace", "workspace_dir abgeleitet")
        check(settings.default_keep_runs == 7, "keep_runs übernommen")
        check(settings.port_globs == ("/dev/ttyUSB*", "/dev/ttyACM*"), "port_globs geparst")
        check(
            settings.flash_tool_paths == ("/opt/flashtools",),
            "Standard-Pfad für Flash-Werkzeuge",
        )
        settings.ensure_dirs()
        check((data_dir / "workspace").is_dir(), "Verzeichnisse angelegt")

        (data_dir / "options.json").write_text("{kaputt", encoding="utf-8")
        fallback = load_settings(data_dir)
        check(fallback.max_concurrent == 1, "defekte options.json führt zu Standardwerten")

        (data_dir / "options.json").write_text(json.dumps({"max_concurrent": 99}), encoding="utf-8")
        check(load_settings(data_dir).max_concurrent == 8, "Werte werden begrenzt")

    print("\n[2] Umgebungsvariablen überschreiben Optionen")
    os.environ["BUILD_STATION_MAX_CONCURRENT"] = "2"
    os.environ["BUILD_STATION_OUTPUT_DIR"] = "/tmp/bs-out"
    os.environ["BUILD_STATION_FLASH_TOOL_PATHS"] = "/tmp/tools-a,/tmp/tools-b"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp)
            check(settings.max_concurrent == 2, "env max_concurrent wirkt")
            check(str(settings.output_dir) == "/tmp/bs-out", "env output_dir wirkt")
            check(
                settings.flash_tool_paths == ("/tmp/tools-a", "/tmp/tools-b"),
                "env flash_tool_paths wirkt",
            )
    finally:
        os.environ.pop("BUILD_STATION_MAX_CONCURRENT", None)
        os.environ.pop("BUILD_STATION_OUTPUT_DIR", None)
        os.environ.pop("BUILD_STATION_FLASH_TOOL_PATHS", None)

    print("\n[3] Offsets")
    check(normalize_offset("0x1000") == "0x1000", "hex bleibt hex")
    check(normalize_offset("4096") == "0x1000", "dezimal wird hex")
    check(normalize_offset(None) == "0x0", "leer ergibt 0x0")
    check(normalize_offset("0x10000") == "0x10000", "größerer Offset ok")
    for bad, label in (("0x1500", "nicht 4K-ausgerichtet"), ("abc", "keine Zahl"), ("0x1000000", "zu groß")):
        try:
            normalize_offset(bad)
            check(False, f"{label} abgelehnt")
        except ValidationError:
            check(True, f"{label} abgelehnt")

    print("\n[4] Job-Validierung")
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(
            data_dir=Path(tmp) / "data",
            output_dir=Path(tmp) / "out",
            workspace_dir=Path(tmp) / "ws",
        )
        settings.ensure_dirs()

        default_cmd = validate_job(base_job(command=""), settings)
        check(
            default_cmd["command"].startswith("pio run"),
            f"leerer Befehl bekommt den Standard ({default_cmd['command'][:20]}…)",
        )

        job = validate_job(base_job(name="  Werkstatt  "), settings)
        check(job["name"] == "Werkstatt", "Name getrimmt")
        check(job["flash"]["offset"] == "0x0", "Standard-Offset 0x0")
        check(job["flash"]["enabled"] is False, "Flashen standardmäßig aus")

        env_job = validate_job(base_job(env="A=1\n# Kommentar\nB=2"), settings)
        check(env_job["env"] == {"A": "1", "B": "2"}, "Env-Text geparst")

        flash_job = validate_job(
            base_job(
                flash={
                    "enabled": True,
                    "offset": "0x1000",
                    "baud": 115200,
                    "artifact": "firmware.bin",
                }
            ),
            settings,
        )
        check(flash_job["flash"]["offset"] == "0x1000", "Flash-Offset normalisiert")
        check(flash_job["flash"]["baud"] == 115200, "Baudrate übernommen")

        cases = [
            (base_job(name=""), "leerer Name"),
            (base_job(source_url=""), "leere Quelle"),
            (base_job(builder="docker"), "Docker ohne Image"),
            (base_job(subdir="../etc"), "Pfad-Ausbruch beim Unterverzeichnis"),
            (base_job(timeout=5), "Timeout zu klein"),
            (base_job(keep_runs=0), "keep_runs zu klein"),
            (base_job(flash={"enabled": True, "port": "ttyUSB0"}), "Port ohne /dev/"),
            (base_job(flash={"enabled": True, "artifact": "../x.bin"}), "Artefakt-Ausbruch"),
            (base_job(flash={"enabled": True, "command": "flash-now"}), "Flash-Kommando ohne {file}"),
        ]
        for data, label in cases:
            try:
                validate_job(data, settings)
                check(False, f"{label} abgelehnt")
            except ValidationError:
                check(True, f"{label} abgelehnt")

        no_flash = Settings(
            data_dir=Path(tmp) / "data",
            output_dir=Path(tmp) / "out",
            workspace_dir=Path(tmp) / "ws",
            flash_enabled=False,
        )
        try:
            validate_job(base_job(flash={"enabled": True}), no_flash)
            check(False, "Flashen global deaktiviert wird abgelehnt")
        except ValidationError:
            check(True, "Flashen global deaktiviert wird abgelehnt")

        no_native = Settings(
            data_dir=Path(tmp) / "data",
            output_dir=Path(tmp) / "out",
            workspace_dir=Path(tmp) / "ws",
            enable_native_builder=False,
        )
        try:
            validate_job(base_job(), no_native)
            check(False, "native Builder deaktiviert wird abgelehnt")
        except ValidationError:
            check(True, "native Builder deaktiviert wird abgelehnt")

    print("\n[4b] Automatische Nachinstallation der Flash-Werkzeuge")
    with tempfile.TemporaryDirectory() as tool_tmp:
        dirs = {
            "data_dir": Path(tool_tmp) / "data",
            "output_dir": Path(tool_tmp) / "out",
            "workspace_dir": Path(tool_tmp) / "ws",
        }
        check(Settings(**dirs).auto_install_flash_tools is True, "standardmäßig aktiv")
        os.environ["BUILD_STATION_AUTO_INSTALL_FLASH_TOOLS"] = "0"
        try:
            disabled = load_settings(Path(tool_tmp) / "data2")
            check(
                disabled.auto_install_flash_tools is False,
                "per BUILD_STATION_AUTO_INSTALL_FLASH_TOOLS abschaltbar",
            )
            check(
                disabled.as_dict()["auto_install_flash_tools"] is False,
                "im API-Abbild enthalten",
            )
        finally:
            os.environ.pop("BUILD_STATION_AUTO_INSTALL_FLASH_TOOLS", None)

        explicit = Settings(**dirs, auto_install_flash_tools=False)
        check(explicit.auto_install_flash_tools is False, "direkt abschaltbar")

    print("\n[5] Job-Serialisierung")
    job = Job(name="Rund", source_url="/tmp/x", command="true")
    job.flash = FlashConfig(enabled=True, offset="0x1000", baud=115200, erase=True)
    restored = Job.from_dict(json.loads(json.dumps(job.to_dict())))
    check(restored.flash.enabled is True, "Flash-Flag erhalten")
    check(restored.flash.offset == "0x1000", "Offset erhalten")
    check(restored.flash.erase is True, "Erase erhalten")
    check(Job.from_dict({"name": "x", "builder": "quatsch"}).builder == "native", "unbekannter Builder korrigiert")

    print("\n[6] JobStore")
    with tempfile.TemporaryDirectory() as tmp:
        store = JobStore(Path(tmp) / "jobs.json")
        jobs = {job.id: job}
        store.save(jobs)
        check(not (Path(tmp) / "jobs.tmp").exists(), "kein temporärer Rest")
        loaded = store.load()
        check(list(loaded) == [job.id], "Job wieder geladen")
        check(loaded[job.id].status == "idle", "Status beim Laden zurückgesetzt")
        (Path(tmp) / "jobs.json").write_text("kein json", encoding="utf-8")
        check(store.load() == {}, "defekte Datei ergibt leere Liste")

    print("\n[7] Pfad-Helfer und Fortschritt")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        check(safe_join(base, "a", "b") == (base / "a" / "b"), "safe_join erlaubt Unterordner")
        try:
            safe_join(base, "..", "etc")
            check(False, "safe_join blockt Ausbruch")
        except ValidationError:
            check(True, "safe_join blockt Ausbruch")
    check(safe_relpath("a/b.bin"), "relativer Pfad ok")
    check(not safe_relpath("../x"), "relativer Ausbruch erkannt")
    check(parse_progress("Writing at 0x00010000... (42 %)") == 42, "Prozent erkannt")
    check(parse_progress("kein Fortschritt") is None, "ohne Prozent None")

    print("\n=====================================")
    if FAILS:
        print(f"{len(FAILS)} Test(s) fehlgeschlagen:")
        for item in FAILS:
            print(" - " + item)
        return 1
    print("Alle Core-Tests erfolgreich")
    return 0


sys.exit(main())
