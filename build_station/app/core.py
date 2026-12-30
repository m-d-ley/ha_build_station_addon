"""Einstellungen, Pfade, Datenmodelle und Persistenz für Build Station."""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

APP_NAME = "Build Station"
VERSION = "1.0.10"

# Standard-Befehl, wenn im Formular keiner angegeben wird: PlatformIO-Projekt
# bauen und die Firmware in den Ausgabeordner kopieren.
DEFAULT_BUILD_COMMAND = 'pio run && cp .pio/build/*/firmware.bin "$OUT/"'

# Verzeichnisse, deren "bin" auf den PATH der Builds gelegt wird.
DEFAULT_TOOL_PATHS = ("/opt/flashtools", "/opt/pio", "/data/pylibs")

SOURCE_TYPES = ("git", "archive", "local")
BUILDERS = ("native", "docker")
STATUS_IDLE = "idle"
STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
FINAL_STATES = (STATUS_SUCCESS, STATUS_FAILED, STATUS_CANCELLED)

MAX_ARCHIVE_BYTES = 300 * 1024 * 1024
MAX_ARTIFACT_ENTRIES = 1000
ARTIFACT_SUFFIXES = (".bin", ".hex", ".uf2", ".elf", ".img")
DEFAULT_OFFSET = "0x0"
OFFSET_STEP = 0x1000
OFFSET_MAX = 0xFFFFFF

ENV_OVERRIDES = {
    "BUILD_STATION_DATA_DIR": "data_dir",
    "BUILD_STATION_OUTPUT_DIR": "output_dir",
    "BUILD_STATION_WORKSPACE_DIR": "workspace_dir",
    "BUILD_STATION_PORT_GLOBS": "port_globs",
    "BUILD_STATION_ESPTOOL_MODULE": "esptool_module",
    "BUILD_STATION_FLASH_TOOL_PATHS": "flash_tool_paths",
    "BUILD_STATION_TOOL_PATHS": "tool_paths",
    "BUILD_STATION_PLATFORMIO_CORE_DIR": "platformio_core_dir",
    "BUILD_STATION_MAX_CONCURRENT": "max_concurrent",
    "BUILD_STATION_DEFAULT_TIMEOUT": "default_timeout",
    "BUILD_STATION_DEFAULT_BAUD": "default_baud",
    "BUILD_STATION_FLASH_ENABLED": "flash_enabled",
    "BUILD_STATION_AUTO_INSTALL_FLASH_TOOLS": "auto_install_flash_tools",
    "BUILD_STATION_DOCKER_BIN": "docker_bin",
    "BUILD_STATION_GIT_BIN": "git_bin",
    "BUILD_STATION_INGRESS_PORT": "ingress_port",
    "BUILD_STATION_LOG_LEVEL": "log_level",
}


class ValidationError(ValueError):
    """Eingaben des Nutzers sind ungültig."""


class CommandNotFound(RuntimeError):
    """Ein benötigtes Programm fehlt."""


class FlashError(RuntimeError):
    """Flashen nicht möglich (Port, Datei, Werkzeug)."""


# --------------------------------------------------------------------- Pfade
def safe_relpath(name: str) -> bool:
    """True, wenn ein relativer Pfad nicht aus seinem Basisordner ausbricht."""
    path = PurePosixPath(str(name).replace("\\", "/"))
    if path.is_absolute():
        return False
    return not any(part == ".." for part in path.parts)


def safe_join(base: Path, *parts: str) -> Path:
    """Verbinde Teile mit ``base`` und stelle sicher, dass das Ergebnis darin liegt."""
    base_resolved = base.resolve()
    candidate = base_resolved.joinpath(*parts).resolve()
    if candidate != base_resolved and base_resolved not in candidate.parents:
        raise ValidationError("Pfad verlässt das erlaubte Verzeichnis.")
    return candidate


# ---------------------------------------------------------------- Einstellungen
@dataclass
class Settings:
    """Laufzeitkonfiguration aus ``/data/options.json`` plus Umgebungsvariablen."""

    data_dir: Path
    output_dir: Path
    workspace_dir: Path
    max_concurrent: int = 1
    default_timeout: int = 900
    default_keep_runs: int = 5
    enable_native_builder: bool = True
    docker_bin: str = "docker"
    git_bin: str = "git"
    flash_enabled: bool = True
    auto_install_flash_tools: bool = True
    default_baud: int = 460800
    port_globs: tuple[str, ...] = ("/dev/ttyUSB*", "/dev/ttyACM*")
    flash_tool_paths: tuple[str, ...] = ("/opt/flashtools",)
    esptool_module: str = "esptool"
    tool_paths: tuple[str, ...] = DEFAULT_TOOL_PATHS
    platformio_core_dir: str = "/data/platformio"
    log_level: str = "info"
    ingress_port: int = 8099

    @classmethod
    def from_options(cls, options: dict[str, Any] | None = None) -> "Settings":
        raw = dict(options or {})
        data_dir = Path(str(raw.get("data_dir") or "/data"))
        output_dir = Path(str(raw.get("output_dir") or "/share/build_station"))
        workspace_dir = Path(str(raw.get("workspace_dir") or data_dir / "workspace"))

        tool_paths = raw.get("flash_tool_paths")
        if isinstance(tool_paths, str):
            flash_tool_paths = tuple(
                part.strip() for part in tool_paths.split(",") if part.strip()
            )
        elif isinstance(tool_paths, (list, tuple)) and tool_paths:
            flash_tool_paths = tuple(str(item) for item in tool_paths)
        else:
            flash_tool_paths = ("/opt/flashtools",)

        extra_tools = raw.get("tool_paths")
        if isinstance(extra_tools, str):
            tool_paths = tuple(
                part.strip() for part in extra_tools.split(",") if part.strip()
            )
        elif isinstance(extra_tools, (list, tuple)) and extra_tools:
            tool_paths = tuple(str(item) for item in extra_tools)
        else:
            tool_paths = DEFAULT_TOOL_PATHS
        # flash_tool_paths bleibt gültig und wird immer mit durchsucht
        tool_paths = tuple(dict.fromkeys([*tool_paths, *flash_tool_paths]))

        globs = raw.get("port_globs")
        if isinstance(globs, str):
            port_globs = tuple(part.strip() for part in globs.split(",") if part.strip())
        elif isinstance(globs, (list, tuple)) and globs:
            port_globs = tuple(str(item) for item in globs)
        else:
            port_globs = ("/dev/ttyUSB*", "/dev/ttyACM*")

        return cls(
            data_dir=data_dir,
            output_dir=output_dir,
            workspace_dir=workspace_dir,
            max_concurrent=_as_int(raw.get("max_concurrent"), 1, minimum=1, maximum=8),
            default_timeout=_as_int(
                raw.get("default_timeout"), 900, minimum=10, maximum=86400
            ),
            default_keep_runs=_as_int(raw.get("keep_runs"), 5, minimum=1, maximum=100),
            enable_native_builder=_as_bool(raw.get("enable_native_builder"), True),
            docker_bin=str(raw.get("docker_bin") or "docker"),
            git_bin=str(raw.get("git_bin") or "git"),
            flash_enabled=_as_bool(raw.get("flash_enabled"), True),
            auto_install_flash_tools=_as_bool(
                raw.get("auto_install_flash_tools"), True
            ),
            default_baud=_as_int(
                raw.get("default_baud"), 460800, minimum=9600, maximum=2_000_000
            ),
            port_globs=port_globs,
            flash_tool_paths=flash_tool_paths,
            tool_paths=tool_paths,
            platformio_core_dir=str(
                raw.get("platformio_core_dir") or "/data/platformio"
            ),
            esptool_module=str(raw.get("esptool_module") or "esptool"),
            log_level=str(raw.get("log_level") or "info"),
            ingress_port=_as_int(raw.get("ingress_port"), 8099, minimum=1, maximum=65535),
        )

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.output_dir, self.workspace_dir):
            path.mkdir(parents=True, exist_ok=True)

    def as_dict(self) -> dict[str, Any]:
        return {
            "data_dir": str(self.data_dir),
            "output_dir": str(self.output_dir),
            "workspace_dir": str(self.workspace_dir),
            "max_concurrent": self.max_concurrent,
            "default_timeout": self.default_timeout,
            "default_keep_runs": self.default_keep_runs,
            "enable_native_builder": self.enable_native_builder,
            "docker_bin": self.docker_bin,
            "git_bin": self.git_bin,
            "flash_enabled": self.flash_enabled,
            "auto_install_flash_tools": self.auto_install_flash_tools,
            "default_baud": self.default_baud,
            "port_globs": list(self.port_globs),
            "flash_tool_paths": list(self.flash_tool_paths),
            "tool_paths": list(self.tool_paths),
            "default_build_command": DEFAULT_BUILD_COMMAND,
            "platformio_core_dir": self.platformio_core_dir,
            "esptool_module": self.esptool_module,
            "log_level": self.log_level,
            "ingress_port": self.ingress_port,
            "version": VERSION,
        }


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "an")


def _as_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def load_settings(data_dir: str | Path = "/data") -> Settings:
    """Optionen aus ``options.json`` lesen; Umgebungsvariablen haben Vorrang."""
    options: dict[str, Any] = {}
    options_file = Path(data_dir) / "options.json"
    if options_file.is_file():
        try:
            loaded = json.loads(options_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                options = loaded
        except (OSError, ValueError):
            options = {}

    for env_key, option_key in ENV_OVERRIDES.items():
        if env_key in os.environ and os.environ[env_key] != "":
            options[option_key] = os.environ[env_key]

    if "data_dir" not in options:
        options["data_dir"] = str(data_dir)
    return Settings.from_options(options)


# ---------------------------------------------------------------- Flash-Optionen
@dataclass
class FlashConfig:
    """Wie das Ergebnis eines Jobs auf ein Gerät gebracht wird."""

    enabled: bool = False
    artifact: str = "auto"
    port: str = "auto"
    offset: str = DEFAULT_OFFSET
    baud: int = 460800
    erase: bool = False
    auto_after_build: bool = False
    command: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_offset(value: Any) -> str:
    """Akzeptiert ``0x1000`` oder ``4096`` und liefert eine hexadezimale Schreibweise."""
    text = str(value if value not in (None, "") else DEFAULT_OFFSET).strip().lower()
    try:
        number = int(text, 16) if text.startswith("0x") else int(text, 10)
    except ValueError as err:
        raise ValidationError(f"Offset '{value}' ist keine Zahl (z. B. 0x0).") from err
    if number < 0 or number > OFFSET_MAX:
        raise ValidationError("Offset muss zwischen 0x0 und 0xFFFFFF liegen.")
    if number % OFFSET_STEP:
        raise ValidationError("Offset muss ein Vielfaches von 0x1000 sein.")
    return f"0x{number:X}"


# ------------------------------------------------------------------------ Job
@dataclass
class Job:
    """Ein Build-Job mit optionaler Flash-Konfiguration."""

    name: str = "Unbenannter Job"
    id: str = field(default_factory=lambda: __import__("uuid").uuid4().hex[:12])
    source_type: str = "git"
    source_url: str = ""
    ref: str | None = None
    subdir: str | None = None
    builder: str = "native"
    image: str | None = None
    command: str = ""
    network: str = "bridge"
    env: dict[str, str] = field(default_factory=dict)
    timeout: int = 900
    keep_runs: int = 5
    enabled: bool = True
    created: float = field(default_factory=lambda: __import__("time").time())
    flash: FlashConfig = field(default_factory=FlashConfig)

    # Laufzeitzustand (persistiert, damit die UI nach einem Neustart stimmt)
    status: str = STATUS_IDLE
    last_run_id: str | None = None
    last_run_at: float | None = None
    last_duration: float | None = None
    last_error: str | None = None
    run_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["flash"] = self.flash.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Job":
        known = {f for f in cls.__dataclass_fields__ if f != "flash"}
        kwargs = {key: value for key, value in data.items() if key in known}
        job = cls(**kwargs)
        flash_data = data.get("flash")
        if isinstance(flash_data, dict):
            job.flash = FlashConfig(
                enabled=bool(flash_data.get("enabled", False)),
                artifact=str(flash_data.get("artifact") or "auto"),
                port=str(flash_data.get("port") or "auto"),
                offset=str(flash_data.get("offset") or DEFAULT_OFFSET),
                baud=int(flash_data.get("baud") or 460800),
                erase=bool(flash_data.get("erase", False)),
                auto_after_build=bool(flash_data.get("auto_after_build", False)),
                command=str(flash_data.get("command") or ""),
            )
        job.env = {str(k): str(v) for k, v in (job.env or {}).items()}
        if job.source_type not in SOURCE_TYPES:
            job.source_type = "git"
        if job.builder not in BUILDERS:
            job.builder = "native"
        job.timeout = max(10, int(job.timeout or 900))
        job.keep_runs = max(1, int(job.keep_runs or 5))
        return job


def validate_job(data: dict[str, Any], settings: Settings, base: Job | None = None) -> dict[str, Any]:
    """Eingaben aus der Oberfläche in ein speicherbares Job-Dict überführen."""
    merged: dict[str, Any] = base.to_dict() if base is not None else {}
    merged.update({key: value for key, value in data.items() if value is not None})

    name = str(merged.get("name", "")).strip()
    if not name:
        raise ValidationError("Bitte einen Namen für den Job angeben.")
    if len(name) > 80:
        raise ValidationError("Der Name darf höchstens 80 Zeichen enthalten.")

    source_type = str(merged.get("source_type", "git"))
    if source_type not in SOURCE_TYPES:
        raise ValidationError(f"Unbekannte Quellenart: {source_type}")

    source_url = str(merged.get("source_url", "")).strip()
    if not source_url:
        raise ValidationError("Bitte eine Quelle angeben (Git-URL, Archiv-URL oder Pfad).")

    ref = str(merged.get("ref") or "").strip() or None
    subdir = str(merged.get("subdir") or "").strip().strip("/") or None
    if subdir and not safe_relpath(subdir):
        raise ValidationError("Das Unterverzeichnis darf das Projekt nicht verlassen.")

    builder = str(merged.get("builder", "native"))
    if builder not in BUILDERS:
        raise ValidationError(f"Unbekannter Builder: {builder}")
    if builder == "native" and not settings.enable_native_builder:
        raise ValidationError(
            "Der Builder 'native' ist in den Add-on-Optionen deaktiviert."
        )

    command = str(merged.get("command", "")).strip() or DEFAULT_BUILD_COMMAND

    image = str(merged.get("image") or "").strip() or None
    if builder == "docker" and not image:
        raise ValidationError("Für den Docker-Builder wird ein Image benötigt.")

    try:
        timeout = int(merged.get("timeout", settings.default_timeout))
    except (TypeError, ValueError) as err:
        raise ValidationError("Timeout muss eine ganze Zahl in Sekunden sein.") from err
    if not 10 <= timeout <= 86400:
        raise ValidationError("Timeout muss zwischen 10 und 86400 Sekunden liegen.")

    try:
        keep_runs = int(merged.get("keep_runs", settings.default_keep_runs))
    except (TypeError, ValueError) as err:
        raise ValidationError("Anzahl der Aufbewahrungen muss eine ganze Zahl sein.") from err
    if not 1 <= keep_runs <= 100:
        raise ValidationError("Es müssen zwischen 1 und 100 Läufe aufbewahrt werden.")

    env = _validate_env(merged.get("env"))
    flash = _validate_flash(merged.get("flash"), settings)

    return {
        "name": name,
        "source_type": source_type,
        "source_url": source_url,
        "ref": ref,
        "subdir": subdir,
        "builder": builder,
        "image": image,
        "command": command,
        "network": str(merged.get("network") or "bridge").strip() or "bridge",
        "env": env,
        "timeout": timeout,
        "keep_runs": keep_runs,
        "enabled": bool(merged.get("enabled", True)),
        "flash": flash,
    }


def _validate_env(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if isinstance(value, str):
        env: dict[str, str] = {}
        for line in value.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            env[key.strip()] = val.strip()
        return env
    if not isinstance(value, dict):
        raise ValidationError("Umgebungsvariablen müssen als Objekt übergeben werden.")
    env = {}
    for key, val in value.items():
        key = str(key).strip()
        if not key:
            continue
        if not key.replace("_", "").isalnum() or not key[0].isalpha():
            raise ValidationError(f"Ungültiger Variablenname: {key}")
        env[key] = str(val)
    return env


def _validate_flash(value: Any, settings: Settings) -> dict[str, Any]:
    raw = value if isinstance(value, dict) else {}
    enabled = bool(raw.get("enabled", False))
    if enabled and not settings.flash_enabled:
        raise ValidationError(
            "Flashen ist in den Add-on-Optionen deaktiviert (flash_enabled)."
        )

    artifact = str(raw.get("artifact") or "auto").strip()
    if artifact != "auto" and not safe_relpath(artifact):
        raise ValidationError("Der Artefakt-Pfad darf das Lauf-Verzeichnis nicht verlassen.")

    port = str(raw.get("port") or "auto").strip()
    if port != "auto" and not port.startswith("/dev/"):
        raise ValidationError("Der Port muss mit /dev/ beginnen oder 'auto' sein.")

    offset = normalize_offset(raw.get("offset", DEFAULT_OFFSET))

    try:
        baud = int(raw.get("baud") or settings.default_baud)
    except (TypeError, ValueError) as err:
        raise ValidationError("Baudrate muss eine ganze Zahl sein.") from err
    if not 9600 <= baud <= 2_000_000:
        raise ValidationError("Baudrate muss zwischen 9600 und 2000000 liegen.")

    command = str(raw.get("command") or "").strip()
    if command and "{file}" not in command:
        raise ValidationError(
            "Eigener Flash-Befehl braucht den Platzhalter {file} (z. B. avrdude -U flash:w:{file})."
        )

    return {
        "enabled": enabled,
        "artifact": artifact,
        "port": port,
        "offset": offset,
        "baud": baud,
        "erase": bool(raw.get("erase", False)),
        "auto_after_build": bool(raw.get("auto_after_build", False)),
        "command": command,
    }


# ---------------------------------------------------------------------- Store
class JobStore:
    """Jobs als JSON unter ``<data_dir>/jobs.json`` ablegen."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def load(self) -> dict[str, Job]:
        with self._lock:
            if not self.path.is_file():
                return {}
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        jobs: dict[str, Job] = {}
        for item in data.get("jobs", []):
            try:
                job = Job.from_dict(item)
            except (TypeError, ValueError):
                continue
            job.status = STATUS_IDLE
            jobs[job.id] = job
        return jobs

    def save(self, jobs: dict[str, Job]) -> None:
        payload = {"version": 1, "jobs": [job.to_dict() for job in jobs.values()]}
        serialized = json.dumps(payload, indent=2, ensure_ascii=False)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(serialized, encoding="utf-8")
            os.replace(tmp, self.path)


def parse_progress(line: str) -> int | None:
    """Prozentwert aus esptool-Ausgaben lesen (``... (42 %)``)."""
    match = re.search(r"\(\s*(\d{1,3})\s*%\)", line)
    if not match:
        return None
    return max(0, min(100, int(match.group(1))))
