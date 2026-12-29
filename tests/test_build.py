"""Build-Engine: Quellen, Prozesse, Artefakte, Aufräumen."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "build_station"))

from app.builder import BuildManager  # noqa: E402
from app.core import Settings, ValidationError  # noqa: E402
from app.runner import ProcessRunner  # noqa: E402

FAILS: list[str] = []


def check(condition: bool, message: str) -> None:
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        FAILS.append(message)


def wait_for(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def make_manager(tmp: str, **overrides) -> BuildManager:
    settings = Settings(
        data_dir=Path(tmp) / "data",
        output_dir=Path(tmp) / "out",
        workspace_dir=Path(tmp) / "ws",
        max_concurrent=2,
        default_timeout=30,
        default_keep_runs=2,
        port_globs=(),
        **overrides,
    )
    settings.ensure_dirs()
    return BuildManager(settings)


def local_job(manager: BuildManager, source: Path, command: str, **extra):
    return manager.add_job(
        {
            "name": extra.pop("name", "Test"),
            "source_type": "local",
            "source_url": str(source),
            "builder": "native",
            "command": command,
            **extra,
        }
    )


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        project = root / "projekt"
        project.mkdir()
        (project / "hello.txt").write_text("hallo\n", encoding="utf-8")
        (project / "sub").mkdir()
        (project / "sub" / "nested.bin").write_bytes(b"\x01\x02")

        manager = make_manager(tmp)

        print("\n[1] Erfolgreicher Build (lokale Quelle, native)")
        job = local_job(
            manager,
            project,
            'mkdir -p "$OUT" && cp "$SRC/hello.txt" "$OUT/" && cp -r "$SRC/sub" "$OUT/sub" && echo fertig',
        )
        run_id = manager.start(job.id)
        run = manager.wait(run_id, timeout=30)
        check(run is not None and run.status == "success", f"Status success (ist {run.status}, {run.error})")
        check(run.returncode == 0, f"Exit-Code 0 (ist {run.returncode})")
        check(run.duration is not None and run.duration >= 0, "Dauer gemessen")
        artifacts = {entry["path"] for entry in run.artifacts}
        check("hello.txt" in artifacts, f"Artefakt übernommen ({sorted(artifacts)})")
        check("sub/nested.bin" in artifacts, "Unterordner-Artefakt übernommen")
        check(
            wait_for(lambda: (manager.run_dir(job.id, run_id) / "meta.json").is_file()),
            "meta.json geschrieben",
        )
        meta = json.loads((manager.run_dir(job.id, run_id) / "meta.json").read_text(encoding="utf-8"))
        check(meta["status"] == "success", "meta.json enthält Status")
        check(meta["job"]["name"] == "Test", "meta.json enthält Job")
        check(wait_for(lambda: len(manager.list_runs(job.id)) == 1), "Verlauf enthält den Lauf")
        refreshed = manager.get_job(job.id)
        check(refreshed.last_run_id == run_id, "Job verweist auf letzten Lauf")
        check(refreshed.run_count == 1, "Zähler erhöht")

        print("\n[2] Log-Abruf mit Offset")
        slice_one = manager.log_slice(run_id, 0)
        check("fertig" in slice_one["chunk"], "Log enthält Programmausgabe")
        check(slice_one["offset"] > 0, "Offset fortgeschrieben")
        slice_two = manager.log_slice(run_id, slice_one["offset"])
        check(slice_two["chunk"] == "", "kein doppelter Inhalt ab Offset")
        check(manager.log_slice(run_id, 0)["run"]["status"] == "success", "Status im Log-Abruf")

        print("\n[3] Fehlschlagender Build")
        failing = local_job(manager, project, "echo kaputt && exit 3", name="Kaputt")
        fail_run = manager.wait(manager.start(failing.id), timeout=30)
        check(fail_run.status == "failed", f"Status failed (ist {fail_run.status})")
        check("Exit-Code 3" in (fail_run.error or ""), f"Fehler nennt Exit-Code ({fail_run.error})")

        print("\n[4] Abbruch")
        slow = local_job(manager, project, "sleep 30 && echo nie", name="Langsam")
        slow_id = manager.start(slow.id)
        time.sleep(0.6)
        check(manager.cancel(slow_id), "Abbruch angefordert")
        slow_run = manager.wait(slow_id, timeout=20)
        check(slow_run.status == "cancelled", f"Status cancelled (ist {slow_run.status})")

        print("\n[5] Timeout im Runner")
        runner = ProcessRunner(root / "timeout.log")
        try:
            runner.run(["/bin/sh", "-c", "sleep 5"], timeout=1)
            check(False, "Timeout löst TimeoutError aus")
        except TimeoutError as err:
            check(runner.timed_out, f"Timeout erkannt ({err})")
        check((root / "timeout.log").is_file(), "Logdatei auch bei Timeout geschrieben")

        print("\n[6] Fehlendes Programm")
        runner2 = ProcessRunner(root / "missing.log")
        try:
            runner2.run(["gibt-es-sicher-nicht-12345"])
            check(False, "fehlendes Programm gemeldet")
        except Exception as err:  # CommandNotFound
            check("nicht gefunden" in str(err), f"klare Meldung ({err})")

        print("\n[7] Aufräumen (keep_runs=2)")
        for _ in range(3):
            manager.wait(manager.start(job.id), timeout=30)
        check(
            wait_for(lambda: len([p for p in (manager.output_root() / job.id).iterdir() if p.is_dir()]) <= 2),
            "nur zwei Läufe behalten",
        )

        print("\n[8] Archiv-Quelle mit Wrapper-Ordner")
        archive = root / "projekt.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("projekt-main/readme.txt", "archiv\n")
            zf.writestr("projekt-main/firmware.bin", b"\x00firmware")
            zf.writestr("../boese.txt", "ausbruch")
        archive_job = manager.add_job(
            {
                "name": "Archiv",
                "source_type": "archive",
                "source_url": str(archive),
                "builder": "native",
                "command": 'mkdir -p "$OUT" && cp "$SRC/firmware.bin" "$OUT/"',
            }
        )
        archive_run = manager.wait(manager.start(archive_job.id), timeout=30)
        check(archive_run.status == "success", f"Archiv-Build success (ist {archive_run.status}: {archive_run.error})")
        check(
            {entry["path"] for entry in archive_run.artifacts} == {"firmware.bin"},
            "Wrapper-Ordner wurde abgeflacht",
        )
        check(not (root / "boese.txt").exists(), "Archiv-Ausbruch blockiert")

        print("\n[9] Git-Quelle")
        repo = root / "repo"
        repo.mkdir()
        (repo / "app.txt").write_text("aus git\n", encoding="utf-8")
        git_env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "t@example.org",
        }
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env=git_env)
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True, env=git_env)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True, env=git_env)
        git_job = manager.add_job(
            {
                "name": "Git",
                "source_type": "git",
                "source_url": str(repo),
                "ref": "main",
                "builder": "native",
                "command": 'mkdir -p "$OUT" && cp "$SRC/app.txt" "$OUT/"',
            }
        )
        git_run = manager.wait(manager.start(git_job.id), timeout=60)
        check(git_run.status == "success", f"Git-Build success (ist {git_run.status}: {git_run.error})")
        check({entry["path"] for entry in git_run.artifacts} == {"app.txt"}, "Artefakt aus Arbeitskopie")

        print("\n[10] Docker-Builder (Fake-CLI)")
        argv_file = root / "docker_args.json"
        os.environ["FAKE_DOCKER_ARGS"] = str(argv_file)
        fake = root / "fake-docker"
        fake.write_text(
            """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
Path(os.environ["FAKE_DOCKER_ARGS"]).write_text(json.dumps(args))

mounts = {}
index = 0
while index < len(args):
    if args[index] == "-v" and index + 1 < len(args):
        parts = args[index + 1].split(":")
        if len(parts) >= 2:
            mounts[parts[1]] = parts[0]
    index += 1
out = Path(mounts.get("/out", "."))
out.mkdir(parents=True, exist_ok=True)
(out / "container.bin").write_bytes(b"docker")
sys.exit(0)
""",
            encoding="utf-8",
        )
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        manager.settings.docker_bin = str(fake)
        docker_job = manager.add_job(
            {
                "name": "Docker",
                "source_type": "local",
                "source_url": str(project),
                "builder": "docker",
                "image": "alpine:3.20",
                "command": "echo hallo",
                "network": "none",
                "env": {"NODE_ENV": "production"},
            }
        )
        docker_run = manager.wait(manager.start(docker_job.id), timeout=60)
        check(docker_run.status == "success", f"Docker-Build success (ist {docker_run.status}: {docker_run.error})")
        argv = json.loads(argv_file.read_text(encoding="utf-8"))
        check("--network" in argv and argv[argv.index("--network") + 1] == "none", "Netzwerk gesetzt")
        check(any(arg.endswith(":/src:rw") for arg in argv), "Projekt nach /src gemountet")
        check(any(arg.endswith(":/out:rw") for arg in argv), "Ausgabe nach /out gemountet")
        check("alpine:3.20" in argv, "Image übergeben")
        check("NODE_ENV=production" in argv, "Job-Env übergeben")
        check(
            {entry["path"] for entry in docker_run.artifacts} == {"container.bin"},
            "Container-Ausgabe als Artefakt",
        )

        print("\n[11] Deaktivierter Job und fehlende Quelle")
        disabled = local_job(manager, project, "true", name="Aus")
        manager.update_job(disabled.id, {"enabled": False})
        try:
            manager.start(disabled.id)
            check(False, "deaktivierter Job abgelehnt")
        except ValidationError:
            check(True, "deaktivierter Job abgelehnt")

        missing = manager.add_job(
            {
                "name": "Fehlt",
                "source_type": "local",
                "source_url": str(root / "gibt-es-nicht"),
                "builder": "native",
                "command": "true",
            }
        )
        missing_run = manager.wait(manager.start(missing.id), timeout=30)
        check(missing_run.status == "failed", "fehlender Pfad führt zu failed")
        check("existiert nicht" in (missing_run.error or ""), f"klare Meldung ({missing_run.error})")

        print("\n[12] Löschen")
        manager.delete_job(job.id)
        check(manager.get_job(job.id) is None, "Job entfernt")
        check(not (manager.output_root() / job.id).exists(), "Ausgabedateien entfernt")

    print("\n=====================================")
    if FAILS:
        print(f"{len(FAILS)} Test(s) fehlgeschlagen:")
        for item in FAILS:
            print(" - " + item)
        return 1
    print("Alle Build-Tests erfolgreich")
    return 0


sys.exit(main())
