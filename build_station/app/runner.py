"""Prozessausführung mit Logdatei, Timeout, Abbruch und Fortschritt."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
from pathlib import Path
from typing import Callable

from .core import CommandNotFound, parse_progress

_LOGGER = logging.getLogger(__name__)


class ProcessRunner:
    """Führt Kommandos sequenziell aus und schreibt die Ausgabe in eine Logdatei.

    Eine Instanz gehört zu genau einem Build-Lauf oder Flash-Vorgang; alle
    Kommandos eines Laufs landen in derselben Datei (Append).
    """

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self.process: subprocess.Popen[str] | None = None
        self.cancelled = threading.Event()
        self.timed_out = False
        self.progress: int | None = None
        self.returncode: int | None = None
        self._lock = threading.Lock()
        self._watchdog: threading.Timer | None = None
        self._handle: object | None = None

    # ------------------------------------------------------------- Steuerung
    def cancel(self) -> None:
        """Bricht den laufenden Prozess ab (SIGTERM, danach SIGKILL)."""
        self.cancelled.set()
        self._kill(signal.SIGTERM)
        killer = threading.Timer(5.0, self._kill, args=(signal.SIGKILL,))
        killer.daemon = True
        killer.start()

    def _kill(self, sig: int) -> None:
        with self._lock:
            process = self.process
        if process is None or process.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(process.pid), sig)
        except (ProcessLookupError, PermissionError):
            try:
                process.send_signal(sig)
            except (ProcessLookupError, ValueError):  # pragma: no cover
                pass

    def _on_timeout(self) -> None:
        self.timed_out = True
        self._kill(signal.SIGKILL)

    # ------------------------------------------------------------------ Log
    def _open_log(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.log_path.open("a", encoding="utf-8")

    def _close_log(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is not None:
            try:
                handle.close()
            except OSError:  # pragma: no cover
                pass

    def write(self, text: str, *, blank_line_before: bool = False) -> None:
        """Zeile ins Log schreiben (und damit für die UI sichtbar machen)."""
        if self._handle is None:
            return
        try:
            if blank_line_before:
                self._handle.write("\n")
            self._handle.write(text.rstrip("\n") + "\n")
            self._handle.flush()
        except (OSError, ValueError):  # pragma: no cover
            pass

    # --------------------------------------------------------------- Ausführen
    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: int | None = None,
        progress: bool = False,
        on_line: Callable[[str], None] | None = None,
    ) -> int:
        """Kommandos ausführen, Ausgabe streamen, Exit-Code zurückgeben."""
        self._open_log()
        try:
            self.write(f"$ {' '.join(args)}", blank_line_before=True)

            try:
                self.process = subprocess.Popen(
                    list(args),
                    cwd=str(cwd) if cwd is not None else None,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                    start_new_session=True,
                )
            except FileNotFoundError as err:
                raise CommandNotFound(f"Programm nicht gefunden: {args[0]}") from err
            except OSError as err:
                raise CommandNotFound(f"Prozess konnte nicht gestartet werden: {err}") from err

            if timeout:
                self._watchdog = threading.Timer(timeout, self._on_timeout)
                self._watchdog.daemon = True
                self._watchdog.start()

            try:
                assert self.process.stdout is not None
                for line in self.process.stdout:
                    text = line.rstrip("\n")
                    self.write(text)
                    if progress:
                        value = parse_progress(text)
                        if value is not None:
                            self.progress = value
                    if on_line is not None:
                        try:
                            on_line(text)
                        except Exception:  # noqa: BLE001 - Callback darf den Lauf nicht beenden
                            _LOGGER.exception("on_line-Callback fehlgeschlagen")
                    if self.cancelled.is_set():
                        self._kill(signal.SIGTERM)

                self.returncode = self.process.wait()
            finally:
                if self._watchdog is not None:
                    self._watchdog.cancel()
                    self._watchdog = None
        finally:
            self._close_log()
            with self._lock:
                self.process = None

        if self.timed_out:
            raise TimeoutError(f"Zeitüberschreitung nach {timeout}s")
        return self.returncode
