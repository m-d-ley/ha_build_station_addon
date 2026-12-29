"""Prüft Add-on-Metadaten, Dateiverweise und Importe (auch in der CI)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "build_station"
FAILS: list[str] = []

REQUIRED_KEYS = (
    "name",
    "version",
    "slug",
    "description",
    "arch",
    "startup",
    "boot",
    "ingress",
    "ingress_port",
    "options",
    "schema",
)


def check(condition: bool, message: str) -> None:
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        FAILS.append(message)


def main() -> int:
    import importlib.util

    print("[1] config.yaml")
    if importlib.util.find_spec("yaml") is None:
        print("  (PyYAML fehlt – übersprungen)")
        config = {}
    else:
        import yaml

        config = yaml.safe_load((ADDON / "config.yaml").read_text(encoding="utf-8"))
    for key in REQUIRED_KEYS:
        check(key in config, f"Schlüssel '{key}' vorhanden")
    check(config.get("slug") == "build_station", "slug passt zum Ordnernamen")
    check(bool(config.get("version")), "Version gesetzt")
    check(config.get("ingress") is True and config.get("ingress_port") == 8099, "Ingress aktiv")
    options = config.get("options") or {}
    schema = config.get("schema") or {}
    missing = [key for key in options if key not in schema]
    check(not missing, f"options und schema deckungsgleich (fehlt: {missing})")
    extra = [key for key in schema if key not in options]
    check(not extra, f"kein Schema ohne Standardwert (fehlt: {extra})")
    check("uart" in config and "usb" in config, "Gerätezugriff (uart/usb) deklariert")

    print("\n[2] Dateien")
    for name in ("Dockerfile", "run.sh", "requirements.txt", "icon.png", "logo.png", "README.md"):
        check((ADDON / name).is_file(), f"{name} vorhanden")
    for name in ("index.html", "app.js", "style.css"):
        check((ADDON / "app" / "static" / name).is_file(), f"static/{name} vorhanden")
    check((ROOT / "repository.yaml").is_file(), "repository.yaml vorhanden")

    print("\n[3] Dockerfile-Verweise")
    dockerfile = (ADDON / "Dockerfile").read_text(encoding="utf-8")
    for target in ("app", "run.sh", "requirements.txt"):
        check(f"COPY {target}" in dockerfile, f"COPY {target}")
    check("EXPOSE 8099" in dockerfile, "Port 8099 exponiert")
    check("/run.sh" in dockerfile.split("CMD")[-1], "CMD startet run.sh")

    print("\n[4] Python-Importe")
    sys.path.insert(0, str(ADDON))
    try:
        import app.builder  # noqa: F401
        import app.core  # noqa: F401
        import app.flasher  # noqa: F401
        import app.runner  # noqa: F401
        import app.sources  # noqa: F401
        import app.web  # noqa: F401

        check(True, "alle Module importierbar")
    except Exception as err:  # noqa: BLE001
        check(False, f"Import fehlgeschlagen: {err}")

    print("\n[5] repository.yaml")
    if importlib.util.find_spec("yaml"):
        import yaml

        repo = yaml.safe_load((ROOT / "repository.yaml").read_text(encoding="utf-8"))
        check("name" in repo and "url" in repo, "Name und URL gesetzt")

    print("\n[6] JSON")
    for path in ROOT.rglob("*.json"):
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            check(False, f"{path} ungültig: {err}")

    print("\n[7] Repository-Verweise")
    if importlib.util.find_spec("yaml"):
        import yaml

        repo = yaml.safe_load((ROOT / "repository.yaml").read_text(encoding="utf-8"))
        url = str(repo.get("url", ""))
        check(url.startswith("https://github.com/"), f"repository.yaml enthält GitHub-URL ({url})")
        check(config.get("url") == url, "config.yaml und repository.yaml nutzen dieselbe URL")
        maintainer = str(repo.get("maintainer", ""))
        check(bool(maintainer) and maintainer in url, f"Maintainer passt zur URL ({maintainer})")

    # Platzhalter zusammensetzen, damit dieses Skript sich nicht selbst findet.
    needle = "your-github" + "-handle"
    placeholders = []
    for candidate in ROOT.rglob("*"):
        if not candidate.is_file() or ".git" in candidate.parts:
            continue
        if candidate.resolve() == Path(__file__).resolve():
            continue
        if candidate.suffix not in {".md", ".yaml", ".yml", ".toml", ".py", ".js", ".json"}:
            continue
        text = candidate.read_text(encoding="utf-8", errors="ignore")
        if needle in text or "example.invalid/build" in text:
            placeholders.append(str(candidate.relative_to(ROOT)))
    check(not placeholders, f"keine Platzhalter mehr ({placeholders})")

    print("\n=====================================")
    if FAILS:
        print(f"{len(FAILS)} Prüfung(en) fehlgeschlagen:")
        for item in FAILS:
            print(" - " + item)
        return 1
    print("Metadaten in Ordnung")
    return 0


if __name__ == "__main__":
    sys.exit(main())
