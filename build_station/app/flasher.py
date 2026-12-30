"""Flashen der fertigen Binaries – per esptool oder eigenem Befehl."""

from __future__ import annotations

import glob
import importlib.util
import logging
import os
import shutil
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .builder import read_log
from .core import (
    ARTIFACT_SUFFIXES,
    FINAL_STATES,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    FlashError,
    Job,
    Settings,
    ValidationError,
    normalize_offset,
    parse_progress,
    safe_join,
)
from .runner import ProcessRunner

_LOGGER = logging.getLogger(__name__)

MAX_FLASH_LOG_READ = 64 * 1024
FLASH_TIMEOUT = 900


@dataclass
class FlashJob:
    """Ein Flash-Vorgang für ein Artefakt aus einem Lauf."""

    flash_id: str
    job_id: str
    run_id: str
    artifact: str
    port: str
    offset: str
    baud: int
    erase: bool
    trigger: str = "manual"
    status: str = STATUS_QUEUED
    progress: int = 0
    started: float | None = None
    finished: float | None = None
    error: str | None = None
    log_path: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "flash_id": self.flash_id,
            "job_id": self.job_id,
            "run_id": self.run_id,
            "artifact": self.artifact,
            "port": self.port,
            "offset": self.offset,
            "baud": self.baud,
            "erase": self.erase,
            "trigger": self.trigger,
            "status": self.status,
            "progress": self.progress,
            "started": self.started,
            "finished": self.finished,
            "error": self.error,
        }


def _esptool_names(settings: Settings) -> tuple[str, ...]:
    module = settings.esptool_module
    return (module, f"{module}.py", "esptool", "esptool.py")


def _module_has_main(module: str) -> bool:
    """``python -m <modul>`` funktioniert nur mit einem ``__main__``-Modul."""
    try:
        return importlib.util.find_spec(f"{module}.__main__") is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _tool_dirs(settings: Settings) -> list[str]:
    """Alle Werkzeug-Verzeichnisse: ``tool_paths`` plus ``flash_tool_paths``."""
    merged = [*settings.tool_paths, *settings.flash_tool_paths]
    return list(dict.fromkeys(merged))


def _tool_bin_dirs(settings: Settings) -> list[Path]:
    return [
        Path(item) / "bin"
        for item in _tool_dirs(settings)
        if (Path(item) / "bin").is_dir()
    ]


def resolve_binary(settings: Settings, names: tuple[str, ...]) -> list[str] | None:
    """Sucht ein CLI-Binary in den Werkzeug-Verzeichnissen und im PATH."""
    for bin_dir in _tool_bin_dirs(settings):
        for name in names:
            candidate = bin_dir / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return [str(candidate)]
    for name in names:
        binary = shutil.which(name)
        if binary:
            return [binary]
    return None


def resolve_platformio(settings: Settings) -> list[str] | None:
    """Ermittelt das PlatformIO-Kommando (``pio``)."""
    return resolve_binary(settings, ("pio", "platformio"))


def resolve_esptool(settings: Settings) -> list[str] | None:
    """Ermittelt, wie esptool aufgerufen werden kann.

    Reihenfolge:
    1. CLI-Binary in ``flash_tool_paths/<pfad>/bin`` (dort installiert das Image)
    2. CLI-Binary im PATH
    3. ``python -m esptool`` – nur wenn das Modul ein ``__main__`` mitbringt

    Gibt ``None`` zurück, wenn nichts davon verfügbar ist.
    """
    for extra in settings.flash_tool_paths:
        base = Path(extra)
        if base.is_dir() and str(base) not in sys.path:
            sys.path.append(str(base))

    found = resolve_binary(settings, _esptool_names(settings))
    if found:
        return found

    module = settings.esptool_module
    if _module_has_main(module):
        return [sys.executable, "-m", module]
    return None


def esptool_diagnostics(settings: Settings) -> dict[str, Any]:
    """Zustand der Flash-Werkzeuge für API und Logausgabe."""
    command = resolve_esptool(settings)
    try:
        module_found = importlib.util.find_spec(settings.esptool_module) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        module_found = False
    return {
        "command": " ".join(command) if command else None,
        "module": settings.esptool_module,
        "module_found": module_found,
        "has_main": _module_has_main(settings.esptool_module),
        "tool_paths": [str(path) for path in settings.flash_tool_paths],
        "existing_tool_paths": [
            str(path) for path in settings.flash_tool_paths if Path(path).is_dir()
        ],
        "python": sys.version.split()[0],
        "pythonpath": os.environ.get("PYTHONPATH", ""),
    }


class FlashManager:
    """Flash-Vorgänge starten, überwachen und abbrechen."""

    def __init__(self, settings: Settings, manager: Any) -> None:
        self.settings = settings
        self.manager = manager
        self.flashes: dict[str, FlashJob] = {}
        self._runners: dict[str, ProcessRunner] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ Ports
    def list_ports(self) -> list[dict[str, str]]:
        """Serielle Geräte aus den konfigurierten Globs (plus pyserial, falls da)."""
        found: dict[str, dict[str, str]] = {}

        for pattern in self.settings.port_globs:
            for device in sorted(glob.glob(pattern)):
                found[device] = {"device": device, "label": self._describe(device)}

        try:  # optionale Zusatzinformationen aus pyserial
            from serial.tools import list_ports as serial_ports

            for info in serial_ports.comports():
                found.setdefault(
                    info.device,
                    {"device": info.device, "label": info.description or info.device},
                )
        except Exception:  # noqa: BLE001 - pyserial ist optional
            pass

        return [found[device] for device in sorted(found)]

    @staticmethod
    def _describe(device: str) -> str:
        name = Path(device).name
        try:
            for entry in Path("/dev/serial/by-id").iterdir():
                if entry.resolve() == Path(device).resolve():
                    return f"{name} – {entry.name}"
        except OSError:
            pass
        return name

    # ------------------------------------------------------------------ Start
    def start(
        self,
        job: Job,
        run_id: str,
        *,
        artifact: str | None = None,
        port: str | None = None,
        offset: str | None = None,
        baud: int | None = None,
        erase: bool | None = None,
        trigger: str = "manual",
    ) -> str:
        if not self.settings.flash_enabled:
            raise FlashError("Flashen ist in den Add-on-Optionen deaktiviert.")
        if not job.flash.enabled:
            raise FlashError(
                "Für diesen Job ist das Flashen nicht aktiviert (Job bearbeiten → Flashen)."
            )

        target = self._resolve_artifact(job, run_id, artifact)
        device = self._resolve_port(port or job.flash.port)
        try:
            flash_offset = normalize_offset(offset or job.flash.offset)
        except ValidationError as err:
            raise FlashError(str(err)) from err
        baudrate = int(baud or job.flash.baud or self.settings.default_baud)
        do_erase = job.flash.erase if erase is None else bool(erase)

        run_dir = self.manager.run_dir(job.id, run_id)
        if run_dir is None:
            raise FlashError("Lauf nicht gefunden.")

        flash_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
        flash = FlashJob(
            flash_id=flash_id,
            job_id=job.id,
            run_id=run_id,
            artifact=target.relative_to(run_dir / "artifacts").as_posix(),
            port=device,
            offset=flash_offset,
            baud=baudrate,
            erase=do_erase,
            trigger=trigger,
            log_path=run_dir / f"flash-{flash_id}.log",
        )
        with self._lock:
            self.flashes[flash_id] = flash

        thread = threading.Thread(
            target=self._run,
            args=(flash, job, target),
            name=f"flash-{flash_id}",
            daemon=True,
        )
        thread.start()
        return flash_id

    def _resolve_artifact(self, job: Job, run_id: str, override: str | None) -> Path:
        run_dir = self.manager.run_dir(job.id, run_id)
        if run_dir is None:
            raise FlashError("Lauf nicht gefunden.")
        art_root = run_dir / "artifacts"
        wanted = (override or job.flash.artifact or "auto").strip()

        if wanted == "auto":
            candidates = [
                path
                for path in art_root.rglob("*")
                if path.is_file() and path.suffix.lower() in ARTIFACT_SUFFIXES
            ]
            if not candidates:
                raise FlashError(
                    "Kein flashbares Artefakt gefunden (erwartet: "
                    + ", ".join(ARTIFACT_SUFFIXES)
                    + ")."
                )
            preferred = [path for path in candidates if "firmware" in path.name.lower()]
            target = max(preferred or candidates, key=lambda path: path.stat().st_size)
        else:
            try:
                target = safe_join(art_root, wanted)
            except ValidationError as err:
                raise FlashError(str(err)) from err
            if not target.is_file():
                raise FlashError(f"Artefakt nicht gefunden: {wanted}")

        if target.suffix.lower() not in ARTIFACT_SUFFIXES:
            raise FlashError(
                f"Dateityp '{target.suffix}' wird nicht geflasht (erlaubt: "
                + ", ".join(ARTIFACT_SUFFIXES)
                + ")."
            )
        return target

    def _resolve_port(self, wanted: str) -> str:
        if wanted and wanted != "auto":
            if not Path(wanted).exists():
                raise FlashError(f"Port {wanted} existiert nicht.")
            return wanted
        ports = self.list_ports()
        if not ports:
            raise FlashError(
                "Kein serielles Gerät gefunden. USB-Kabel prüfen oder Port fest eintragen."
            )
        return ports[0]["device"]

    # -------------------------------------------------------------- Ausführen
    def _commands(
        self,
        job: Job,
        artifact: Path,
        port: str,
        offset: str,
        baud: int,
        erase: bool,
    ) -> list[tuple[list[str], int, int]]:
        """Schritte als (Argumente, Progress-Start, Progress-Ende)."""
        template = job.flash.command.strip()
        if template:
            rendered = (
                template.replace("{file}", str(artifact))
                .replace("{port}", port)
                .replace("{offset}", offset)
                .replace("{baud}", str(baud))
            )
            return [(["/bin/sh", "-c", rendered], 0, 100)]

        esptool = resolve_esptool(self.settings)
        if esptool is None:
            raise FlashError(
                "esptool ist in diesem Image nicht verfügbar. Add-on neu bauen bzw. "
                "aktualisieren (das Image installiert esptool und bricht bei Fehlern ab) "
                "oder ein eigenes Flash-Kommando im Job hinterlegen."
            )

        base = [
            *esptool,
            "--chip",
            "auto",
            "--port",
            port,
            "--baud",
            str(baud),
        ]
        steps: list[tuple[list[str], int, int]] = []
        if erase:
            steps.append((top_level(base, "erase_flash"), 0, 15))
            steps.append((top_level(base, "write_flash", offset, str(artifact)), 15, 100))
        else:
            steps.append((top_level(base, "write_flash", offset, str(artifact)), 0, 100))
        return steps

    def _run(self, flash: FlashJob, job: Job, artifact: Path) -> None:
        assert flash.log_path is not None
        runner = ProcessRunner(flash.log_path)
        self._runners[flash.flash_id] = runner
        flash.status = STATUS_RUNNING
        flash.started = time.time()

        try:
            steps = self._commands(
                job, artifact, flash.port, flash.offset, flash.baud, flash.erase
            )
            runner.write(
                f"=== Flashen von {flash.artifact} auf {flash.port} "
                f"(Offset {flash.offset}, {flash.baud} Baud) ===",
                blank_line_before=True,
            )
            for args, start, end in steps:
                span = max(1, end - start)

                def on_line(text: str, start: int = start, span: int = span) -> None:
                    percent = parse_progress(text)
                    if percent is not None:
                        mapped = start + (percent * span) // 100
                        flash.progress = max(flash.progress, min(100, mapped))

                returncode = runner.run(
                    args, timeout=FLASH_TIMEOUT, progress=True, on_line=on_line
                )
                if returncode != 0:
                    raise FlashError(f"Flash-Befehl endete mit Exit-Code {returncode}.")

            flash.status = STATUS_SUCCESS
            flash.progress = 100
            runner.write("=== Flashen erfolgreich ===")
        except TimeoutError as err:
            flash.status = STATUS_FAILED
            flash.error = str(err)
            runner.write(f"FEHLER: {err}")
        except FlashError as err:
            flash.status = STATUS_CANCELLED if runner.cancelled.is_set() else STATUS_FAILED
            if flash.status == STATUS_FAILED:
                flash.error = str(err)
            runner.write(f"FEHLER: {err}")
        except Exception as err:  # noqa: BLE001 - alles in der UI zeigen
            flash.status = STATUS_FAILED
            flash.error = f"Unerwarteter Fehler: {err}"
            _LOGGER.exception("Flashen fehlgeschlagen")
            runner.write(f"FEHLER: {err}")
        finally:
            flash.finished = time.time()
            if runner.cancelled.is_set() and flash.status == STATUS_SUCCESS:
                flash.status = STATUS_CANCELLED
            if flash.status == STATUS_CANCELLED and not flash.error:
                flash.error = "Abgebrochen."
            self._runners.pop(flash.flash_id, None)

    # ------------------------------------------------------------------ Abruf
    def get(self, flash_id: str) -> FlashJob | None:
        with self._lock:
            return self.flashes.get(flash_id)

    def cancel(self, flash_id: str) -> bool:
        flash = self.get(flash_id)
        runner = self._runners.get(flash_id)
        if flash is None or runner is None or flash.status in FINAL_STATES:
            return False
        runner.cancel()
        return True

    def log_slice(
        self, flash_id: str, offset: int = 0, max_bytes: int = MAX_FLASH_LOG_READ
    ) -> dict[str, Any]:
        flash = self.get(flash_id)
        if flash is None or flash.log_path is None:
            raise KeyError("Flash-Vorgang nicht gefunden.")
        chunk, next_offset, size = read_log(flash.log_path, offset, max_bytes)
        return {
            "offset": next_offset,
            "size": size,
            "chunk": chunk,
            "flash": flash.to_dict(),
        }

    def wait(self, flash_id: str, timeout: float | None = None) -> FlashJob | None:
        deadline = time.monotonic() + timeout if timeout else None
        while True:
            flash = self.get(flash_id)
            if flash is None or flash.status in FINAL_STATES:
                return flash
            if deadline is not None and time.monotonic() > deadline:
                return flash
            time.sleep(0.05)

    def active(self) -> int:
        with self._lock:
            return len(
                [flash for flash in self.flashes.values() if flash.status not in FINAL_STATES]
            )


def top_level(args: list[str], *extra: str) -> list[str]:
    """esptool-Subkommando anhängen (bleibt lesbar in Logs)."""
    return [*args, *extra]


def device_available(path: str) -> bool:
    """Kleiner Helfer für die API: Gerätedatei vorhanden und zugreifbar?"""
    return os.path.exists(path) and os.access(path, os.R_OK | os.W_OK)


def device_status(path: str) -> dict[str, bool | str | None]:
    """Zustand einer Gerätedatei – getrennt nach vorhanden/lesbar/schreibbar.

    Wichtig für die Oberfläche: "nicht schreibbar" heißt nicht "nicht nutzbar".
    Häufigste Ursachen sind fehlende Rechte im Container oder ein Gerät, das ein
    anderer Prozess hält. Die Auswahl bleibt deshalb immer möglich.
    """
    exists = os.path.exists(path)
    readable = exists and os.access(path, os.R_OK)
    writable = exists and os.access(path, os.W_OK)
    problem = None
    if not exists:
        problem = "im Container nicht vorhanden"
    elif not writable:
        problem = "keine Schreibrechte im Container"
    return {
        "device": path,
        "exists": exists,
        "readable": readable,
        "writable": writable,
        "problem": problem,
    }
