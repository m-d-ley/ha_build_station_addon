"""HTTP-API und Weboberfläche – bewusst nur mit der Standardbibliothek."""

from __future__ import annotations

import json
import logging
import os
import re
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from .builder import BuildManager
from .core import (
    APP_NAME,
    VERSION,
    FlashError,
    Settings,
    ValidationError,
    load_settings,
    safe_join,
)
from .flasher import (
    FlashManager,
    device_status,
    esptool_diagnostics,
    resolve_esptool,
    resolve_platformio,
)
from .runner import ProcessRunner

_LOGGER = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
MAX_BODY_BYTES = 1024 * 1024
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class ApiError(Exception):
    """Fehler mit HTTP-Status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message

# Werkzeuge, die zur Laufzeit nachinstalliert werden können.
TOOL_SPECS: dict[str, dict[str, Any]] = {
    "esptool": {
        "label": "esptool",
        "packages": ("esptool", "pyserial"),
        "hint": "Flashen von ESP32/ESP8266",
    },
    "platformio": {
        "label": "PlatformIO",
        # Obergrenze: Core 7 ändert die Paketverwaltung; die Platformdaten in
        # /data/platformio sollen zu dem Core passen, der sie geschrieben hat.
        "packages": ("platformio>=6.1.15,<7",),
        "hint": "Builds mit pio run",
    },
}


def install_commands(
    settings: Settings, target: str, tool: str = "esptool"
) -> list[list[str]]:
    """Befehle zum Nachinstallieren eines Werkzeugs – erst Wheels, dann Quelltext."""
    spec = TOOL_SPECS.get(tool)
    if spec is None:
        raise ApiError(404, f"Unbekanntes Werkzeug: {tool}")
    common = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-cache-dir",
        "--no-warn-script-location",
        "--disable-pip-version-check",
        "--timeout",
        "20",
        "--retries",
        "2",
        "--upgrade",
        "--target",
        target,
        *spec["packages"],
    ]
    split = common.index("--disable-pip-version-check") + 1
    wheels_first = [*common[:split], "--only-binary=:all:", *common[split:]]
    return [wheels_first, common]




class Api:
    """Routing und Geschäftslogik der JSON-API."""

    def __init__(
        self, manager: BuildManager, flasher: FlashManager, settings: Settings
    ) -> None:
        self.manager = manager
        self.flasher = flasher
        self.settings = settings
        self._install_threads: dict[str, threading.Thread] = {}
        # Zustand je Werkzeug (esptool, platformio) – None solange nichts lief.
        self._installs: dict[str, dict[str, Any]] = {}
        self.routes: list[tuple[str, re.Pattern[str], Callable[..., tuple[int, Any]]]] = [
            ("GET", re.compile(r"^/api/health$"), self.health),
            ("GET", re.compile(r"^/api/settings$"), self.get_settings),
            ("GET", re.compile(r"^/api/tools$"), self.get_tools),
            (
                "POST",
                re.compile(r"^/api/tools/(?P<tool>[a-z]+)/install$"),
                self.start_tool_install,
            ),
            (
                "GET",
                re.compile(r"^/api/tools/(?P<tool>[a-z]+)/install$"),
                self.tool_install_state,
            ),
            (
                "POST",
                re.compile(r"^/api/tools/platformio/reset$"),
                self.reset_platformio,
            ),
            ("GET", re.compile(r"^/api/jobs$"), self.list_jobs),
            ("POST", re.compile(r"^/api/jobs$"), self.create_job),
            ("GET", re.compile(r"^/api/jobs/(?P<job_id>[\w-]+)$"), self.get_job),
            ("PUT", re.compile(r"^/api/jobs/(?P<job_id>[\w-]+)$"), self.update_job),
            ("DELETE", re.compile(r"^/api/jobs/(?P<job_id>[\w-]+)$"), self.delete_job),
            ("POST", re.compile(r"^/api/jobs/(?P<job_id>[\w-]+)/run$"), self.run_job),
            ("GET", re.compile(r"^/api/jobs/(?P<job_id>[\w-]+)/runs$"), self.list_runs),
            ("GET", re.compile(r"^/api/runs/(?P<run_id>[\w-]+)$"), self.get_run),
            ("POST", re.compile(r"^/api/runs/(?P<run_id>[\w-]+)/cancel$"), self.cancel_run),
            ("GET", re.compile(r"^/api/runs/(?P<run_id>[\w-]+)/log$"), self.run_log),
            (
                "GET",
                re.compile(r"^/api/runs/(?P<run_id>[\w-]+)/artifacts$"),
                self.run_artifacts,
            ),
            ("POST", re.compile(r"^/api/runs/(?P<run_id>[\w-]+)/flash$"), self.flash_run),
            ("GET", re.compile(r"^/api/flash/ports$"), self.flash_ports),
            ("GET", re.compile(r"^/api/flash/(?P<flash_id>[\w-]+)$"), self.get_flash),
            ("GET", re.compile(r"^/api/flash/(?P<flash_id>[\w-]+)/log$"), self.flash_log),
            (
                "POST",
                re.compile(r"^/api/flash/(?P<flash_id>[\w-]+)/cancel$"),
                self.cancel_flash,
            ),
            ("POST", re.compile(r"^/api/reload$"), self.reload_jobs),
        ]

    # ---------------------------------------------------------------- Routing
    def dispatch(
        self, method: str, path: str, query: dict[str, list[str]], body: dict[str, Any] | None
    ) -> tuple[int, Any]:
        allowed: list[str] = []
        for route_method, pattern, handler in self.routes:
            match = pattern.match(path)
            if match is None:
                continue
            if route_method != method:
                allowed.append(route_method)
                continue
            return handler(query=query, body=body or {}, **match.groupdict())
        if allowed:
            raise ApiError(405, f"Methode {method} nicht erlaubt (erlaubt: {', '.join(allowed)})")
        raise ApiError(404, f"Unbekannter Endpunkt: {path}")

    # ---------------------------------------------------------------- Helfer
    @staticmethod
    def _int_param(query: dict[str, list[str]], name: str, default: int) -> int:
        try:
            return int(query.get(name, [str(default)])[0])
        except (TypeError, ValueError):
            return default

    def _job_or_404(self, job_id: str):
        job = self.manager.get_job(job_id)
        if job is None:
            raise ApiError(404, "Job nicht gefunden.")
        return job

    def _run_or_404(self, run_id: str):
        run = self.manager.get_run(run_id)
        if run is None:
            raise ApiError(404, "Lauf nicht gefunden.")
        return run

    # --------------------------------------------------------------- Endpunkte
    def health(self, *, query, body) -> tuple[int, Any]:
        return 200, {
            "status": "ok",
            "app": APP_NAME,
            "version": VERSION,
            "jobs": len(self.manager.jobs),
            "active_builds": self.manager.idle_runs(),
            "active_flashes": self.flasher.active(),
        }

    def get_settings(self, *, query, body) -> tuple[int, Any]:
        return 200, {"settings": self.settings.as_dict(), "tools": self._tools()}

    def get_tools(self, *, query, body) -> tuple[int, Any]:
        return 200, {"tools": self._tools()}

    def _tools(self) -> dict[str, Any]:
        import shutil

        esptool = resolve_esptool(self.settings)
        platformio = resolve_platformio(self.settings)
        return {
            "git": shutil.which(self.settings.git_bin) is not None,
            "docker": shutil.which(self.settings.docker_bin) is not None,
            "esptool": esptool is not None,
            "esptool_command": " ".join(esptool) if esptool else None,
            "esptool_detail": esptool_diagnostics(self.settings),
            "platformio": platformio is not None,
            "platformio_command": " ".join(platformio) if platformio else None,
            "platformio_core": self._platformio_core_info(),
            "installable": [
                {
                    "name": name,
                    "label": spec["label"],
                    "hint": spec["hint"],
                    "available": (esptool if name == "esptool" else platformio) is not None,
                }
                for name, spec in TOOL_SPECS.items()
            ],
            "serial_ports": self._ports_payload(),
        }

    def _ports_payload(self) -> list[dict[str, Any]]:
        """Portliste mit Zustand – wird von /api/jobs und /api/flash/ports genutzt."""
        payload = []
        for port in self.flasher.list_ports():
            status = device_status(port["device"])
            payload.append(
                {
                    **port,
                    "exists": status["exists"],
                    "writable": status["writable"],
                    "problem": status["problem"],
                }
            )
        return payload

    def _platformio_versions(self) -> tuple[str | None, str | None]:
        """Installierte Core-Version und die, die den Cache geschrieben hat."""
        installed = None
        try:
            from importlib.metadata import version as dist_version

            installed = dist_version("platformio")
        except Exception:  # noqa: BLE001 - nicht installiert oder kein Metadatensatz
            installed = None
        marker = Path(self.settings.platformio_core_dir) / ".build_station_core"
        cached = None
        try:
            cached = marker.read_text(encoding="utf-8").strip() or None
        except OSError:
            cached = None
        return installed, cached

    def _platformio_core_info(self) -> dict[str, Any]:
        core = Path(self.settings.platformio_core_dir)
        installed, cached = self._platformio_versions()
        has_data = any((core / name).exists() for name in ("platforms", "packages"))
        hint = None
        if has_data and cached is None:
            # Daten ohne Vermerk stammen aus einer früheren Version (oder aus
            # einem Abbruch) – dann passen sie nicht sicher zum Core.
            hint = (
                "PlatformIO-Daten liegen ohne Versionsvermerk vor (frühere Version oder "
                "abgebrochener Download)."
            )
        elif cached is not None and installed is not None and installed != cached:
            hint = f"PlatformIO-Daten stammen von Version {cached}, installiert ist {installed}."
        return {
            "core_dir": str(core),
            "version": installed,
            "cached_version": cached,
            "has_data": has_data,
            "reset_hint": hint,
        }

    def note_platformio_version(self) -> dict[str, Any]:
        """Vermerkt die Core-Version – aber nur, wenn der Cache noch leer ist.

        Sonst würde der Start die Herkunft alter Daten überschreiben und der
        Hinweis auf ein Zurücksetzen nie erscheinen.
        """
        core = Path(self.settings.platformio_core_dir)
        installed, _cached = self._platformio_versions()
        info = self._platformio_core_info()
        if not info["has_data"] and installed:
            try:
                core.mkdir(parents=True, exist_ok=True)
                (core / ".build_station_core").write_text(installed, encoding="utf-8")
            except OSError as err:  # pragma: no cover - nur ohne Schreibrechte
                _LOGGER.debug("PlatformIO-Version nicht notierbar: %s", err)
            info = self._platformio_core_info()
        return info

    def reset_platformio(self, *, query, body) -> tuple[int, Any]:
        """Löscht nur den PlatformIO-Cache (Plattformen, Pakete) unterhalb von /data."""
        import shutil

        data_dir = Path(self.settings.data_dir).resolve()
        core = Path(self.settings.platformio_core_dir).expanduser()
        try:
            core = core.resolve()
        except OSError as err:
            raise ApiError(400, f"Pfad nicht auflösbar: {err}") from err
        if core != data_dir and data_dir not in core.parents:
            raise ApiError(
                400,
                f"{core} liegt nicht unter {data_dir} – aus Sicherheitsgründen nicht gelöscht.",
            )

        removed: list[str] = []
        for name in ("platforms", "packages", ".cache", "lock", ".build_station_core"):
            target = core / name
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
                removed.append(name)
            elif target.exists():
                try:
                    target.unlink()
                    removed.append(name)
                except OSError:
                    pass
        _LOGGER.warning(
            "PlatformIO-Daten zurückgesetzt (%s): %s",
            core,
            ", ".join(removed) or "nichts vorhanden",
        )
        return 200, {
            "reset": {"core_dir": str(core), "removed": removed},
            "tools": self._tools(),
        }

    def _install_target(self) -> str:
        """Bevorzugt das Image-Verzeichnis, sonst einen Pfad unter /data."""
        for candidate in self.settings.flash_tool_paths:
            path = Path(candidate)
            if path.is_dir() and os.access(path, os.W_OK):
                return str(path)
        return str(Path(self.settings.data_dir) / "pylibs")

    def _tool_available(self, tool: str) -> tuple[bool, str | None]:
        if tool == "esptool":
            command = resolve_esptool(self.settings)
        elif tool == "platformio":
            command = resolve_platformio(self.settings)
        else:
            raise ApiError(404, f"Unbekanntes Werkzeug: {tool}")
        return command is not None, " ".join(command) if command else None

    def start_tool_install(self, *, query, body, tool: str) -> tuple[int, Any]:
        return 202, {"install": self.begin_install(tool), "tools": self._tools()}

    def tool_install_state(self, *, query, body, tool: str) -> tuple[int, Any]:
        if tool not in TOOL_SPECS:
            raise ApiError(404, f"Unbekanntes Werkzeug: {tool}")
        return 200, {"install": self._installs.get(tool), "tools": self._tools()}

    def begin_install(self, tool: str = "esptool") -> dict[str, Any]:
        """Installation eines Werkzeugs starten (auch beim Start der App nutzbar)."""
        if tool not in TOOL_SPECS:
            raise ApiError(404, f"Unbekanntes Werkzeug: {tool}")
        thread = self._install_threads.get(tool)
        if thread is not None and thread.is_alive():
            raise ApiError(409, "Installation läuft bereits.")

        target = self._install_target()
        state: dict[str, Any] = {
            "status": "running",
            "log": "",
            "error": None,
            "target": target,
            "mode": None,
            "tool": tool,
            "label": TOOL_SPECS[tool]["label"],
        }
        self._installs[tool] = state
        thread = threading.Thread(
            target=self._run_tool_install,
            args=(tool, target),
            name=f"{tool}-install",
            daemon=True,
        )
        self._install_threads[tool] = thread
        thread.start()
        return state

    def _run_tool_install(self, tool: str, target: str) -> None:
        label = TOOL_SPECS[tool]["label"]
        log_path = Path(self.settings.data_dir) / f"{tool}-install.log"
        try:
            log_path.unlink()
        except OSError:
            pass
        runner = ProcessRunner(log_path)
        _LOGGER.info("Installiere %s nach %s", label, target)
        status = "failed"
        error = None
        mode = None
        for attempt, args in enumerate(install_commands(self.settings, target, tool), start=1):
            try:
                returncode = runner.run(args, timeout=300)
            except Exception as err:  # noqa: BLE001 - nächster Versuch
                error = f"Versuch {attempt}: {err}"
                continue
            if returncode == 0:
                status = "success"
                mode = "wheels" if attempt == 1 else "source"
                error = None
                break
            error = f"Versuch {attempt} endete mit Exit-Code {returncode}."

        if status == "success":
            if target not in sys.path:
                sys.path.append(target)
            if target not in self.settings.tool_paths:
                self.settings.tool_paths = (*self.settings.tool_paths, target)
            if target not in self.settings.flash_tool_paths:
                self.settings.flash_tool_paths = (*self.settings.flash_tool_paths, target)

        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
        except OSError:
            tail = ""

        available, command = self._tool_available(tool)
        if status == "success" and not available:
            status = "failed"
            error = f"Installation lief durch, {label} wurde aber nicht gefunden."

        self._installs[tool] = {
            "status": status,
            "log": tail,
            "error": error,
            "target": target,
            "mode": mode,
            "tool": tool,
            "label": label,
            "command": command,
        }
        _LOGGER.info("%s-Installation: %s (%s)", label, status, error or "ok")

    def list_jobs(self, *, query, body) -> tuple[int, Any]:
        return 200, {
            "jobs": self.manager.list_jobs(),
            "settings": self.settings.as_dict(),
            "tools": self._tools(),
        }

    def create_job(self, *, query, body) -> tuple[int, Any]:
        job = self.manager.add_job(body.get("job", body))
        return 201, {"job": self.manager._job_payload(job)}

    def get_job(self, *, query, body, job_id: str) -> tuple[int, Any]:
        job = self._job_or_404(job_id)
        return 200, {"job": self.manager._job_payload(job)}

    def update_job(self, *, query, body, job_id: str) -> tuple[int, Any]:
        job = self.manager.update_job(job_id, body.get("job", body))
        return 200, {"job": self.manager._job_payload(job)}

    def delete_job(self, *, query, body, job_id: str) -> tuple[int, Any]:
        delete_files = query.get("delete_files", ["1"])[0] not in ("0", "false", "no")
        self.manager.delete_job(job_id, delete_files=delete_files)
        return 200, {"deleted": job_id, "files_deleted": delete_files}

    def reload_jobs(self, *, query, body) -> tuple[int, Any]:
        return 200, {"jobs": self.manager.reload_jobs()}

    def run_job(self, *, query, body, job_id: str) -> tuple[int, Any]:
        flash_after = body.get("flash_after")
        run_id = self.manager.start(
            job_id,
            trigger=str(body.get("trigger") or "manual"),
            flash_after=None if flash_after is None else bool(flash_after),
        )
        return 202, {"run_id": run_id}

    def list_runs(self, *, query, body, job_id: str) -> tuple[int, Any]:
        limit = self._int_param(query, "limit", 20)
        return 200, {"runs": self.manager.list_runs(job_id, max(1, min(100, limit)))}

    def get_run(self, *, query, body, run_id: str) -> tuple[int, Any]:
        run = self._run_or_404(run_id)
        return 200, {"run": run.to_dict()}

    def cancel_run(self, *, query, body, run_id: str) -> tuple[int, Any]:
        return 200, {"cancelled": self.manager.cancel(run_id)}

    def run_log(self, *, query, body, run_id: str) -> tuple[int, Any]:
        offset = max(0, self._int_param(query, "offset", 0))
        return 200, self.manager.log_slice(run_id, offset)

    def run_artifacts(self, *, query, body, run_id: str) -> tuple[int, Any]:
        run = self._run_or_404(run_id)
        return 200, {"artifacts": self.manager.artifacts(run.job_id, run_id)}

    def flash_ports(self, *, query, body) -> tuple[int, Any]:
        return 200, {"ports": self._ports_payload()}

    def flash_run(self, *, query, body, run_id: str) -> tuple[int, Any]:
        run = self._run_or_404(run_id)
        job = self._job_or_404(run.job_id)
        flash_id = self.flasher.start(
            job,
            run_id,
            artifact=body.get("artifact") or None,
            port=body.get("port") or None,
            offset=body.get("offset") or None,
            baud=body.get("baud") or None,
            erase=body.get("erase"),
            trigger=str(body.get("trigger") or "manual"),
        )
        return 202, {"flash_id": flash_id}

    def get_flash(self, *, query, body, flash_id: str) -> tuple[int, Any]:
        flash = self.flasher.get(flash_id)
        if flash is None:
            raise ApiError(404, "Flash-Vorgang nicht gefunden.")
        return 200, {"flash": flash.to_dict()}

    def flash_log(self, *, query, body, flash_id: str) -> tuple[int, Any]:
        offset = max(0, self._int_param(query, "offset", 0))
        return 200, self.flasher.log_slice(flash_id, offset)

    def cancel_flash(self, *, query, body, flash_id: str) -> tuple[int, Any]:
        return 200, {"cancelled": self.flasher.cancel(flash_id)}

    # --------------------------------------------------------------- Download
    def resolve_download(self, path: str) -> tuple[Path, str]:
        parts = [part for part in path.split("/") if part]
        if len(parts) < 4 or parts[0] != "download":
            raise ApiError(404, "Unbekannter Pfad.")
        job_id, run_id, *relative = parts[1:]
        run_dir = self.manager.run_dir(job_id, run_id)
        if run_dir is None:
            raise ApiError(404, "Lauf nicht gefunden.")
        try:
            target = safe_join(run_dir, *relative)
        except ValidationError as err:
            raise ApiError(403, str(err)) from err
        if not target.is_file():
            raise ApiError(404, "Datei nicht gefunden.")
        return target, target.name


def make_handler(api: Api) -> type[BaseHTTPRequestHandler]:
    """Handler-Klasse mit gebundener API erzeugen."""

    class Handler(BaseHTTPRequestHandler):
        server_version = f"BuildStation/{VERSION}"
        protocol_version = "HTTP/1.1"

        # ------------------------------------------------------- HTTP-Methoden
        def do_GET(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

        def do_PUT(self) -> None:  # noqa: N802
            self._handle("PUT")

        def do_DELETE(self) -> None:  # noqa: N802
            self._handle("DELETE")

        def do_HEAD(self) -> None:  # noqa: N802
            self._handle("GET", send_body=False)

        # ------------------------------------------------------------- Intern
        def handle(self) -> None:
            """Abgebrochene Verbindungen (Ingress, Browser-Tab) sind normal."""
            try:
                super().handle()
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                self.close_connection = True

        def handle_one_request(self) -> None:
            try:
                super().handle_one_request()
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                self.close_connection = True

        def log_message(self, fmt: str, *args: Any) -> None:
            _LOGGER.debug("%s - %s", self.address_string(), fmt % args)

        def _handle(self, method: str, send_body: bool = True) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)
            try:
                if path.startswith("/download/"):
                    target, filename = api.resolve_download(path)
                    self._send_file(target, filename, send_body)
                    return

                if path.startswith("/api/"):
                    body = (
                        self._read_json()
                        if method in ("POST", "PUT")
                        else None
                    )
                    status, payload = api.dispatch(method, path, query, body)
                    self._send_json(status, payload, send_body)
                    return

                self._send_static(path, send_body)
            except ApiError as err:
                self._send_json(err.status, {"error": err.message}, send_body)
            except ValidationError as err:
                self._send_json(400, {"error": str(err)}, send_body)
            except FlashError as err:
                self._send_json(400, {"error": str(err)}, send_body)
            except KeyError as err:
                self._send_json(404, {"error": str(err).strip("'\"")}, send_body)
            except Exception as err:  # noqa: BLE001 - nie einen Traceback ausliefern
                _LOGGER.exception("Unbehandelter Fehler bei %s %s", method, path)
                self._send_json(500, {"error": f"Interner Fehler: {err}"}, send_body)

        def _read_json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise ApiError(400, "Ungültige Content-Length.") from None
            if length <= 0:
                return {}
            if length > MAX_BODY_BYTES:
                raise ApiError(413, "Anfrage zu groß.")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise ApiError(400, "Ungültiges JSON.") from None
            return data if isinstance(data, dict) else {"value": data}

        # ------------------------------------------------------------ Ausgabe
        def _send_json(self, status: int, payload: Any, send_body: bool = True) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if send_body:
                self.wfile.write(data)

        def _send_file(self, target: Path, filename: str, send_body: bool = True) -> None:
            try:
                size = target.stat().st_size
                handle = target.open("rb")
            except OSError as err:
                raise ApiError(404, f"Datei nicht lesbar: {err}") from err

            with handle:
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    CONTENT_TYPES.get(
                        target.suffix.lower(), "application/octet-stream"
                    ),
                )
                self.send_header("Content-Length", str(size))
                self.send_header(
                    "Content-Disposition", f'attachment; filename="{filename}"'
                )
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if send_body:
                    while True:
                        chunk = handle.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)

        def _base_href(self) -> str:
            """Ingress-Prefix (falls vorhanden) als <base> für relative URLs."""
            prefix = (self.headers.get("X-Ingress-Path") or "").strip().rstrip("/")
            return f"{prefix}/" if prefix else "/"

        def _send_static(self, path: str, send_body: bool = True) -> None:
            relative = "index.html" if path in ("", "/", "/index.html") else path.lstrip("/")
            try:
                target = safe_join(STATIC_DIR, relative)
            except ValidationError as err:
                raise ApiError(403, str(err)) from err
            if not target.is_file():
                raise ApiError(404, "Datei nicht gefunden.")
            content_type = CONTENT_TYPES.get(
                target.suffix.lower(), "application/octet-stream"
            )
            if target.name == "index.html":
                html = target.read_text(encoding="utf-8")
                data = html.replace("{{BASE}}", self._base_href()).encode("utf-8")
            else:
                data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if send_body:
                self.wfile.write(data)

    return Handler


def make_server(api: Api, port: int, host: str = "0.0.0.0") -> ThreadingHTTPServer:
    """Server erzeugen (``port=0`` für Tests: freier Port)."""
    server = ThreadingHTTPServer((host, port), make_handler(api))
    server.daemon_threads = True
    server.api = api  # type: ignore[attr-defined]
    return server


def main() -> int:
    settings = load_settings()
    logging.basicConfig(
        level=getattr(logging, str(settings.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings.ensure_dirs()

    manager = BuildManager(settings)
    flasher = FlashManager(settings, manager)
    manager.flasher = flasher
    api = Api(manager, flasher, settings)

    server = make_server(api, settings.ingress_port)

    def _shutdown(signum: int, frame: Any) -> None:
        _LOGGER.info("Signal %s – beende Build Station", signum)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    esptool = resolve_esptool(settings)
    _LOGGER.info(
        "Flash-Werkzeug: %s",
        " ".join(esptool) if esptool else "esptool NICHT gefunden (eigenes Kommando nötig)",
    )
    _LOGGER.debug("Flash-Diagnose: %s", esptool_diagnostics(settings))
    if resolve_platformio(settings) is not None:
        info = api.note_platformio_version()
        if info.get("reset_hint"):
            _LOGGER.warning(
                "%s – PlatformIO-Daten in der Oberfläche zurücksetzen, "
                "der nächste Build lädt sie neu.",
                info["reset_hint"],
            )

    if settings.auto_install_flash_tools:
        for name in TOOL_SPECS:
            if api._tool_available(name)[0]:
                continue
            try:
                state = api.begin_install(name)
                _LOGGER.info(
                    "%s fehlt – automatische Nachinstallation nach %s gestartet",
                    TOOL_SPECS[name]["label"],
                    state.get("target"),
                )
            except ApiError as err:  # pragma: no cover - nur bei parallelem Start
                _LOGGER.debug("Automatische Installation nicht gestartet: %s", err)
    _LOGGER.info(
        "%s %s läuft auf Port %s (Ausgabe: %s)",
        APP_NAME,
        VERSION,
        settings.ingress_port,
        settings.output_dir,
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
