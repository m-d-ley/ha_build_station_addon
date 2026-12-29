"""Quellen beschaffen: Git-Repository, Archiv (Datei oder HTTP) oder lokaler Ordner."""

from __future__ import annotations

import logging
import shutil
import tarfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse

from .core import MAX_ARCHIVE_BYTES, Job, Settings, safe_relpath
from .runner import ProcessRunner

_LOGGER = logging.getLogger(__name__)

LOCAL_BASE = Path("/config")


class SourceError(RuntimeError):
    """Quelle konnte nicht beschafft werden."""


def fetch_source(job: Job, src_dir: Path, settings: Settings, runner: ProcessRunner) -> Path:
    """Quelle nach ``src_dir`` holen und das Projektverzeichnis zurückgeben."""
    runner.write(f"--- Quelle vorbereiten: {job.source_type} ---", blank_line_before=True)

    if job.source_type == "git":
        return _fetch_git(job, src_dir, settings, runner)
    if job.source_type == "local":
        return _fetch_local(job, src_dir, runner)
    if job.source_type == "archive":
        return _fetch_archive(job, src_dir, runner)

    raise SourceError(f"Unbekannte Quellenart: {job.source_type}")


def _fetch_git(job: Job, src_dir: Path, settings: Settings, runner: ProcessRunner) -> Path:
    args = [settings.git_bin, "clone", "--depth", "1", "--single-branch"]
    if job.ref:
        args += ["--branch", job.ref]
    args += ["--recurse-submodules", "--shallow-submodules", job.source_url, str(src_dir)]

    returncode = runner.run(args, timeout=600)
    if returncode != 0:
        raise SourceError(f"Repository konnte nicht geholt werden (Exit-Code {returncode}).")
    return src_dir


def _fetch_local(job: Job, src_dir: Path, runner: ProcessRunner) -> Path:
    source = Path(job.source_url).expanduser()
    if not source.is_absolute():
        source = LOCAL_BASE / job.source_url
    if not source.exists():
        raise SourceError(f"Lokaler Pfad existiert nicht: {source}")

    if src_dir.exists():
        shutil.rmtree(src_dir, ignore_errors=True)

    if source.is_dir():
        shutil.copytree(
            source, src_dir, symlinks=False, ignore=shutil.ignore_patterns(".git")
        )
    else:
        src_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, src_dir / source.name)

    runner.write(f"Kopiert von {source}")
    return src_dir


def _fetch_archive(job: Job, src_dir: Path, runner: ProcessRunner) -> Path:
    local = _local_archive(job.source_url)
    if local is not None:
        runner.write(f"Nutze lokale Archivdatei {local}")
        archive = local
    elif job.source_url.startswith(("http://", "https://")):
        archive = src_dir.parent / "source.archive"
        _download(job.source_url, archive, runner)
    else:
        raise SourceError(
            "Archivquelle muss eine http(s)-URL, ein file://-URI oder ein "
            f"vorhandener Pfad sein: {job.source_url}"
        )

    extract_dir = src_dir.parent / "extract"
    extract_archive(archive, extract_dir)
    return flatten_single_dir(extract_dir)


def _local_archive(url: str) -> Path | None:
    parsed = urlparse(url)
    if parsed.scheme not in ("", "file"):
        return None
    raw = unquote(parsed.path) if parsed.scheme == "file" else url
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = LOCAL_BASE / raw
    return candidate if candidate.is_file() else None


def _download(url: str, target: Path, runner: ProcessRunner) -> Path:
    runner.write(f"Lade {url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with urllib.request.urlopen(url, timeout=300) as response:  # noqa: S310
            with target.open("wb") as handle:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_ARCHIVE_BYTES:
                        raise SourceError("Archiv ist zu groß (Limit 300 MB).")
                    handle.write(chunk)
    except urllib.error.URLError as err:
        raise SourceError(f"Download fehlgeschlagen: {err}") from err
    except OSError as err:
        raise SourceError(f"Download fehlgeschlagen: {err}") from err

    runner.write(f"Download ok ({total} Bytes)")
    return target


def extract_archive(archive: Path, dest: Path) -> None:
    """Archiv entpacken, ohne Pfad-Ausbrüche zuzulassen."""
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)

    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                if safe_relpath(member.filename):
                    zf.extract(member, dest)
            skipped = [
                m.filename for m in zf.infolist() if not safe_relpath(m.filename)
            ]
        if skipped:
            _LOGGER.warning("Übersprungene Archiv-Einträge: %s", skipped[:5])
        return

    if tarfile.is_tarfile(archive):
        with tarfile.open(archive) as tf:
            members = [m for m in tf.getmembers() if safe_relpath(m.name)]
            tf.extractall(dest, members=members)
        return

    raise SourceError(
        "Unbekanntes Archivformat (unterstützt: zip, tar, tar.gz, tar.bz2, tar.xz)."
    )


def flatten_single_dir(extract_dir: Path) -> Path:
    """GitHub-Archive entpacken in einen Unterordner – diesen als Wurzel nutzen."""
    entries = list(extract_dir.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return extract_dir
