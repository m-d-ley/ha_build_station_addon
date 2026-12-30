"""Jobs verwalten, Builds ausführen, Logs und Artefakte bereitstellen."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .core import (
    FINAL_STATES,
    FlashConfig,
    MAX_ARTIFACT_ENTRIES,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    Job,
    JobStore,
    Settings,
    ValidationError,
    safe_join,
    validate_job,
)
from .runner import ProcessRunner
from .sources import SourceError, fetch_source

_LOGGER = logging.getLogger(__name__)

MAX_LOG_READ = 96 * 1024
HEADER_ARTIFACT_DIR = "artifacts"


@dataclass
class Run:
    """Ein Build-Lauf."""

    run_id: str
    job_id: str
    job_name: str
    trigger: str = "manual"
    status: str = STATUS_QUEUED
    started: float | None = None
    finished: float | None = None
    duration: float | None = None
    returncode: int | None = None
    error: str | None = None
    run_dir: Path | None = None
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    flash_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "job_id": self.job_id,
            "job_name": self.job_name,
            "trigger": self.trigger,
            "status": self.status,
            "started": self.started,
            "finished": self.finished,
            "duration": self.duration,
            "returncode": self.returncode,
            "error": self.error,
            "flash_id": self.flash_id,
            "artifacts": self.artifacts,
            "artifact_count": len(self.artifacts),
        }


class BuildManager:
    """Zentrale Stelle für Jobs, Läufe und Artefakte."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = JobStore(settings.data_dir / "jobs.json")
        self.jobs: dict[str, Job] = self.store.load()
        self.runs: dict[str, Run] = {}
        self.runners: dict[str, ProcessRunner] = {}
        self.flasher: Any = None  # wird beim Start der App gesetzt
        self._lock = threading.RLock()
        self._sem = threading.BoundedSemaphore(settings.max_concurrent)

    # ------------------------------------------------------------------ Pfade
    def output_root(self) -> Path:
        return self.settings.output_dir

    def run_dir(self, job_id: str, run_id: str) -> Path | None:
        if not job_id or not run_id:
            return None
        try:
            candidate = safe_join(self.output_root(), job_id, run_id)
        except ValidationError:
            return None
        return candidate if candidate.is_dir() else None

    # ------------------------------------------------------------------- CRUD
    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._job_payload(job) for job in self.jobs.values()]

    def _job_payload(self, job: Job) -> dict[str, Any]:
        payload = job.to_dict()
        active = [
            run.run_id
            for run in self.runs.values()
            if run.job_id == job.id and run.status not in FINAL_STATES
        ]
        payload["active_run_id"] = active[0] if active else None
        return payload

    def get_job(self, job_id: str) -> Job | None:
        with self._lock:
            return self.jobs.get(job_id)

    def find_job(self, identifier: str) -> Job | None:
        with self._lock:
            job = self.jobs.get(identifier)
            if job is not None:
                return job
            needle = identifier.strip().casefold()
            for candidate in self.jobs.values():
                if candidate.name.casefold() == needle:
                    return candidate
        return None

    def add_job(self, data: dict[str, Any]) -> Job:
        payload = validate_job(data, self.settings)
        flash_payload = payload.pop("flash")
        job = Job(**payload)
        job.flash = FlashConfig(**flash_payload)
        with self._lock:
            self.jobs[job.id] = job
            self.store.save(self.jobs)
        return job

    def update_job(self, job_id: str, data: dict[str, Any]) -> Job:
        with self._lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise KeyError("Job nicht gefunden.")
            payload = validate_job(data, self.settings, base=job)
            for key, value in payload.items():
                if key == "flash":
                    for attr, val in value.items():
                        setattr(job.flash, attr, val)
                else:
                    setattr(job, key, value)
            self.store.save(self.jobs)
        return job

    def delete_job(self, job_id: str, *, delete_files: bool = True) -> None:
        with self._lock:
            job = self.jobs.pop(job_id, None)
            if job is None:
                raise KeyError("Job nicht gefunden.")
            for run in [r for r in self.runs.values() if r.job_id == job_id]:
                runner = self.runners.get(run.run_id)
                if runner is not None:
                    runner.cancel()
            self.store.save(self.jobs)
        if delete_files:
            shutil.rmtree(self.output_root() / job_id, ignore_errors=True)
            shutil.rmtree(self.settings.workspace_dir / job_id, ignore_errors=True)

    def reload_jobs(self) -> int:
        with self._lock:
            self.jobs = self.store.load()
            return len(self.jobs)

    # ------------------------------------------------------------------- Läufe
    def _new_run_id(self) -> str:
        return f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"

    def start(
        self, job_id: str, *, trigger: str = "manual", flash_after: bool | None = None
    ) -> str:
        job = self.get_job(job_id)
        if job is None:
            raise KeyError("Job nicht gefunden.")
        if not job.enabled:
            raise ValidationError("Dieser Job ist deaktiviert.")

        run_id = self._new_run_id()
        run = Run(
            run_id=run_id,
            job_id=job.id,
            job_name=job.name,
            trigger=trigger,
            run_dir=self.output_root() / job.id / run_id,
        )
        with self._lock:
            self.runs[run_id] = run

        thread = threading.Thread(
            target=self._execute,
            args=(run, job, flash_after),
            name=f"build-{run_id}",
            daemon=True,
        )
        thread.start()
        return run_id

    def get_run(self, run_id: str) -> Run | None:
        with self._lock:
            return self.runs.get(run_id)

    def cancel(self, run_id: str) -> bool:
        runner = self.runners.get(run_id)
        run = self.get_run(run_id)
        if runner is None or run is None or run.status in FINAL_STATES:
            return False
        runner.cancel()
        return True

    def wait(self, run_id: str, timeout: float | None = None) -> Run | None:
        deadline = time.monotonic() + timeout if timeout else None
        while True:
            run = self.get_run(run_id)
            if run is None:
                return None
            if run.status in FINAL_STATES:
                return run
            if deadline is not None and time.monotonic() > deadline:
                return run
            time.sleep(0.05)

    # --------------------------------------------------------------- Ausführung
    def _execute(self, run: Run, job: Job, flash_after: bool | None) -> None:
        assert run.run_dir is not None
        run_dir = run.run_dir
        (run_dir / HEADER_ARTIFACT_DIR).mkdir(parents=True, exist_ok=True)
        (run_dir / "src").mkdir(parents=True, exist_ok=True)

        runner = ProcessRunner(run_dir / "build.log")
        self.runners[run.run_id] = runner

        try:
            with self._sem:
                if runner.cancelled.is_set():
                    run.status = STATUS_CANCELLED
                else:
                    run.status = STATUS_RUNNING
                    run.started = time.time()
                    job.status = STATUS_RUNNING
                    try:
                        self._run_steps(run, job, runner)
                        run.status = (
                            STATUS_CANCELLED if runner.cancelled.is_set() else STATUS_SUCCESS
                        )
                    except TimeoutError as err:
                        run.status = STATUS_FAILED
                        run.error = str(err)
                        runner.write(f"FEHLER: {err}")
                    except (SourceError, ValidationError) as err:
                        run.status = (
                            STATUS_CANCELLED if runner.cancelled.is_set() else STATUS_FAILED
                        )
                        if run.status == STATUS_FAILED:
                            run.error = str(err)
                        runner.write(f"FEHLER: {err}")
                    except Exception as err:  # noqa: BLE001 - alles in der UI zeigen
                        run.status = (
                            STATUS_CANCELLED if runner.cancelled.is_set() else STATUS_FAILED
                        )
                        if run.status == STATUS_FAILED:
                            run.error = f"Unerwarteter Fehler: {err}"
                        _LOGGER.exception("Build von %s fehlgeschlagen", job.name)
                        runner.write(f"FEHLER: {err}")
        finally:
            finished = time.time()
            run.finished = finished
            run.duration = round(finished - run.started, 3) if run.started else 0.0
            if runner.cancelled.is_set() and run.status == STATUS_SUCCESS:
                run.status = STATUS_CANCELLED

            job.status = run.status
            job.last_run_id = run.run_id
            job.last_run_at = run.started
            job.last_duration = run.duration
            job.last_error = run.error
            job.run_count += 1

            run.artifacts = self._list_artifacts(run_dir / HEADER_ARTIFACT_DIR)
            self._write_meta(run, job)

            if run.status == STATUS_SUCCESS:
                self._maybe_flash(run, job, runner, flash_after)
                self._write_meta(run, job)

            with self._lock:
                self.store.save(self.jobs)
            self._prune(job)
            self.runners.pop(run.run_id, None)

    def _run_steps(self, run: Run, job: Job, runner: ProcessRunner) -> None:
        assert run.run_dir is not None
        started = time.time()
        src_root = self.settings.workspace_dir / job.id / run.run_id / "src"
        out_dir = run.run_dir / HEADER_ARTIFACT_DIR

        runner.write(
            f"=== Build '{job.name}' gestartet ({run.run_id}) ===\n"
            f"Quelle: {job.source_type} {job.source_url}",
            blank_line_before=True,
        )

        src_root.parent.mkdir(parents=True, exist_ok=True)
        project_root = fetch_source(job, src_root, self.settings, runner)
        if job.subdir:
            project_root = project_root / job.subdir
            if not project_root.is_dir():
                raise SourceError(f"Unterverzeichnis '{job.subdir}' existiert nicht.")

        extra_env: dict[str, str] = {}
        if job.builder == "docker":
            args = self._docker_args(job, project_root, out_dir)
            env = None
        else:
            args = ["/bin/bash", "-lc", job.command]
            env = self._build_env(job, run, project_root, out_dir, extra_env)

        returncode = runner.run(args, cwd=project_root, env=env, timeout=job.timeout)
        run.returncode = returncode
        if returncode != 0:
            raise SourceError(self._failure_reason(run, returncode))

        count = sum(1 for path in out_dir.rglob("*") if path.is_file())
        runner.write(
            f"=== Build abgeschlossen in {time.time() - started:.1f}s, "
            f"{count} Datei(en) in {out_dir} ==="
        )

    def _failure_reason(self, run: Run, returncode: int) -> str:
        """Ergänzt bei bekannten Fehlerbildern einen Hinweis auf die Ursache."""
        message = f"Build-Befehl endete mit Exit-Code {returncode}."
        if run.run_dir is None:
            return message
        try:
            log = (run.run_dir / "build.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return message
        match = re.search(r"KeyError: [\"']([^\"']+)[\"']", log)
        if match and match.group(1).startswith("tool-"):
            package = match.group(1)
            return (
                message
                + f" Das Projekt fordert das PlatformIO-Paket „{package}“ an, die installierte "
                + "Platform kennt diesen Namen aber nicht – PlatformIO hat die Pakete umbenannt "
                + "(u. a. tool-esptoolpy → tool-esptool). Ursache ist ein fest verdrahteter "
                + "Paketname in einem Projekt-Script (meist unter extra_scripts). Lösung: im "
                + "Projekt beide Namen abfragen oder die Platform in platformio.ini festlegen, "
                + "z. B. „platform = espressif32 @ 7.1.3“. Ein Zurücksetzen des "
                + "PlatformIO-Caches hilft hier nicht."
            )
        return message

    def _build_env(
        self,
        job: Job,
        run: Run,
        project_root: Path,
        out_dir: Path,
        extra_env: dict[str, str],
    ) -> dict[str, str]:
        env = dict(os.environ)
        env.update(
            {
                "JOB_ID": job.id,
                "JOB_NAME": job.name,
                "RUN_ID": run.run_id,
                "SRC": str(project_root),
                "OUT": str(out_dir),
                "OUT_DIR": str(out_dir),
                "BUILD_OUTPUT_DIR": str(out_dir),
                "PYTHONUNBUFFERED": "1",
            }
        )
        env.update(job.env)
        env.update(extra_env)

        # Werkzeug-Verzeichnisse auf PATH und PYTHONPATH legen, damit `pio` oder
        # `esptool` auch dann gefunden werden, wenn sie nachinstalliert wurden.
        bin_dirs = [
            str(Path(item) / "bin")
            for item in self.settings.tool_paths
            if (Path(item) / "bin").is_dir()
        ]
        if bin_dirs:
            existing = [part for part in env.get("PATH", "").split(os.pathsep) if part]
            env["PATH"] = os.pathsep.join([*bin_dirs, *existing])
            python_dirs = [
                str(item) for item in self.settings.tool_paths if Path(item).is_dir()
            ]
            current = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
            env["PYTHONPATH"] = os.pathsep.join([*python_dirs, *current])

        # PlatformIO lädt Plattformen/Toolchains sonst bei jedem Lauf neu herunter.
        env.setdefault("PLATFORMIO_CORE_DIR", self.settings.platformio_core_dir)
        return env

    def _docker_args(self, job: Job, project_root: Path, out_dir: Path) -> list[str]:
        args = [
            self.settings.docker_bin,
            "run",
            "--rm",
            "--init",
            "--network",
            job.network or "bridge",
            "-v",
            f"{project_root}:/src:rw",
            "-v",
            f"{out_dir}:/out:rw",
            "-w",
            "/src",
            "-e",
            "SRC=/src",
            "-e",
            "OUT=/out",
            "-e",
            "OUT_DIR=/out",
            "-e",
            f"JOB_ID={job.id}",
        ]
        for key, value in job.env.items():
            args += ["-e", f"{key}={value}"]
        args += [str(job.image), "/bin/sh", "-c", job.command]
        return args

    def _maybe_flash(
        self, run: Run, job: Job, runner: ProcessRunner, flash_after: bool | None
    ) -> None:
        if self.flasher is None or not job.flash.enabled:
            return
        wanted = job.flash.auto_after_build if flash_after is None else flash_after
        if not wanted:
            return
        try:
            run.flash_id = self.flasher.start(job, run.run_id)
            runner.write(f"--- Flashen gestartet ({run.flash_id}) ---")
        except Exception as err:  # noqa: BLE001 - Build bleibt erfolgreich
            runner.write(f"FEHLER beim Flashen: {err}")
            run.error = f"Flashen fehlgeschlagen: {err}"

    def _write_meta(self, run: Run, job: Job) -> None:
        assert run.run_dir is not None
        meta = {
            **run.to_dict(),
            "run_dir": str(run.run_dir),
            "job": {
                "id": job.id,
                "name": job.name,
                "source_type": job.source_type,
                "source_url": job.source_url,
                "ref": job.ref,
                "builder": job.builder,
                "image": job.image,
                "command": job.command,
                "flash": job.flash.to_dict(),
            },
        }
        meta.pop("artifacts", None)
        meta["artifacts"] = run.artifacts
        try:
            (run.run_dir / "meta.json").write_text(
                json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except OSError as err:  # pragma: no cover
            _LOGGER.debug("meta.json nicht schreibbar: %s", err)

    def _list_artifacts(self, root: Path) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        if not root.is_dir():
            return entries
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            try:
                stat = path.stat()
            except OSError:  # pragma: no cover
                continue
            entries.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "size": stat.st_size,
                    "modified": stat.st_mtime,
                }
            )
            if len(entries) >= MAX_ARTIFACT_ENTRIES:
                break
        return entries

    def _prune(self, job: Job) -> None:
        for root in (self.output_root() / job.id, self.settings.workspace_dir / job.id):
            if not root.is_dir():
                continue
            run_dirs = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name)
            for old in run_dirs[: max(0, len(run_dirs) - job.keep_runs)]:
                shutil.rmtree(old, ignore_errors=True)

    # ------------------------------------------------------- Lesen für die API
    def list_runs(self, job_id: str, limit: int = 20) -> list[dict[str, Any]]:
        payload: dict[str, dict[str, Any]] = {}
        job_dir = self.output_root() / job_id
        if job_dir.is_dir():
            for path in sorted(job_dir.iterdir(), reverse=True):
                if not path.is_dir():
                    continue
                meta_file = path / "meta.json"
                if not meta_file.is_file():
                    continue
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                payload[path.name] = {
                    "run_id": path.name,
                    "job_id": job_id,
                    "status": meta.get("status", "unknown"),
                    "started": meta.get("started"),
                    "duration": meta.get("duration"),
                    "artifact_count": len(meta.get("artifacts") or []),
                    "error": meta.get("error"),
                    "flash_id": meta.get("flash_id"),
                    "trigger": meta.get("trigger"),
                }
        with self._lock:
            for run in self.runs.values():
                if run.job_id == job_id:
                    payload[run.run_id] = run.to_dict()
        return sorted(
            payload.values(), key=lambda item: item.get("started") or 0, reverse=True
        )[:limit]

    def artifacts(self, job_id: str, run_id: str) -> list[dict[str, Any]]:
        run = self.get_run(run_id)
        if run is not None and run.artifacts:
            return run.artifacts
        run_dir = self.run_dir(job_id, run_id)
        if run_dir is None:
            return []
        meta_file = run_dir / "meta.json"
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                artifacts = meta.get("artifacts")
                if isinstance(artifacts, list) and artifacts:
                    return artifacts
            except (OSError, ValueError):
                pass
        return self._list_artifacts(run_dir / HEADER_ARTIFACT_DIR)

    def log_slice(self, run_id: str, offset: int = 0, max_bytes: int = MAX_LOG_READ) -> dict[str, Any]:
        run = self.get_run(run_id)
        if run is None or run.run_dir is None:
            raise KeyError("Lauf nicht gefunden.")
        path = run.run_dir / "build.log"
        chunk, next_offset, size = read_log(path, offset, max_bytes)
        return {
            "offset": next_offset,
            "size": size,
            "chunk": chunk,
            "run": run.to_dict(),
        }

    def idle_runs(self) -> int:
        with self._lock:
            return len([r for r in self.runs.values() if r.status not in FINAL_STATES])


def read_log(path: Path, offset: int = 0, max_bytes: int = MAX_LOG_READ) -> tuple[str, int, int]:
    """Logdatei ab ``offset`` lesen und den nächsten Offset zurückgeben."""
    if not path.is_file():
        return "", 0, 0
    size = path.stat().st_size
    start = max(0, min(offset, size))
    with path.open("rb") as handle:
        handle.seek(start)
        chunk = handle.read(max_bytes)
    return chunk.decode("utf-8", "replace"), start + len(chunk), size
