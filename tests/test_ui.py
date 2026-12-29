"""Erststart der Oberfläche: leere Ansicht darf nicht stehen bleiben.

Führt app.js in einer Minimal-DOM (node) aus: Die ersten beiden API-Aufrufe
scheitern (Ingress noch nicht bereit), danach antwortet die API. Die Liste muss
sich ohne Nutzeraktion füllen.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    node = shutil.which("node")
    if node is None:
        print("  skip node nicht installiert – UI-Test übersprungen")
        return 0
    result = subprocess.run(
        [node, str(HERE / "ui_retry_check.js")], check=False, text=True
    )
    print("\n=====================================")
    if result.returncode != 0:
        print("UI-Test fehlgeschlagen")
        return 1
    print("Alle UI-Tests erfolgreich")
    return 0


if __name__ == "__main__":
    sys.exit(main())
