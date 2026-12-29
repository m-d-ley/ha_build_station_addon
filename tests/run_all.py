"""Offline-Test-Suite: keine Home-Assistant-Installation nötig.

Die Tests sprechen die echte HTTP-API an und führen echte Prozesse aus
(Build-Befehle, git, Fake-Docker-CLI, Flash-Skripte).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITES = (
    "test_core.py",
    "test_dockerfile.py",
    "test_build.py",
    "test_flash.py",
    "test_api.py",
    "test_toolchain.py",
    "test_ui.py",
)


def main() -> int:
    failed: list[str] = []
    for suite in SUITES:
        print(f"\n{'=' * 64}\n{suite}\n{'=' * 64}")
        result = subprocess.run([sys.executable, str(HERE / suite)], check=False)
        if result.returncode != 0:
            failed.append(suite)

    print(f"\n{'=' * 64}")
    if failed:
        print(f"FEHLGESCHLAGEN: {', '.join(failed)}")
        return 1
    print("Alle Suiten erfolgreich")
    return 0


if __name__ == "__main__":
    sys.exit(main())
