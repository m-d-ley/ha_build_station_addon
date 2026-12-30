"""HTTP-Endpunkte inklusive Ingress-Pfad, Download und Flashen über die API."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "build_station"))

from app.builder import BuildManager  # noqa: E402
from app.core import VERSION, Settings  # noqa: E402
from app.flasher import FlashManager  # noqa: E402
from app.web import Api, make_server  # noqa: E402

FAILS: list[str] = []


def check(condition: bool, message: str) -> None:
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        FAILS.append(message)


def request(base: str, path: str, method: str = "GET", body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers)


def as_json(raw: bytes):
    return json.loads(raw.decode("utf-8"))


def wait_status(base: str, run_id: str, timeout: float = 30.0) -> str:
    deadline = time.monotonic() + timeout
    status = "?"
    while time.monotonic() < deadline:
        code, raw, _ = request(base, f"/api/runs/{run_id}/log?offset=0")
        if code == 200:
            status = as_json(raw)["run"]["status"]
            if status in ("success", "failed", "cancelled"):
                return status
        time.sleep(0.1)
    return status


def wait_flash(base: str, flash_id: str, timeout: float = 30.0):
    deadline = time.monotonic() + timeout
    payload = {}
    while time.monotonic() < deadline:
        code, raw, _ = request(base, f"/api/flash/{flash_id}/log?offset=0")
        if code == 200:
            payload = as_json(raw)
            if payload["flash"]["status"] in ("success", "failed", "cancelled"):
                return payload["flash"]
        time.sleep(0.1)
    return payload.get("flash", {})


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        (tmp / "dev").mkdir()
        (tmp / "dev" / "ttyUSB0").write_text("", encoding="utf-8")
        project = tmp / "projekt"
        project.mkdir()
        (project / "hello.txt").write_text("hallo api\n", encoding="utf-8")
        (project / "firmware.bin").write_bytes(b"\x00firmware")

        flash_script = tmp / "fake_flash.py"
        flash_script.write_text(
            'import sys\nprint("esptool.py v4.7.2")\n'
            'print("Writing at 0x00010000... (100 %)")\n'
            'print("Hash of data verified.")\n',
            encoding="utf-8",
        )

        settings = Settings(
            data_dir=tmp / "data",
            output_dir=tmp / "out",
            workspace_dir=tmp / "ws",
            flash_enabled=True,
            port_globs=(str(tmp / "dev" / "ttyUSB*"),),
            default_timeout=30,
            platformio_core_dir=str(tmp / "data" / "platformio"),
        )
        settings.ensure_dirs()
        manager = BuildManager(settings)
        flasher = FlashManager(settings, manager)
        manager.flasher = flasher
        api = Api(manager, flasher, settings)

        server = make_server(api, 0, host="127.0.0.1")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        print(f"  (Server läuft auf {base})")

        try:
            print("\n[1] Health und statische Dateien")
            code, raw, _ = request(base, "/api/health")
            payload = as_json(raw)
            check(code == 200 and payload["status"] == "ok", "Health antwortet ok")
            check(payload["version"] == VERSION, f"Version in der Antwort ({payload['version']})")

            code, raw, headers = request(base, "/")
            html = raw.decode("utf-8")
            check(code == 200, "index.html erreichbar")
            check("Build Station" in html, "HTML enthält Titel")
            check('<base href="/">' in html, "Standard-Base gesetzt")
            check("text/html" in headers.get("Content-Type", ""), "Content-Type HTML")

            code, raw, _ = request(
                base, "/", headers={"X-Ingress-Path": "/hassio/ingress/build_station"}
            )
            check(
                '<base href="/hassio/ingress/build_station/">' in raw.decode("utf-8"),
                "Ingress-Pfad landet im base-Tag",
            )

            code, raw, _ = request(base, "/style.css")
            check(code == 200 and b"--accent" in raw, "CSS ausgeliefert")
            code, raw, _ = request(base, "/app.js")
            check(code == 200 and b"Build Station" in raw, "JS ausgeliefert")

            print("\n[2] Einstellungen und Werkzeuge")
            code, raw, _ = request(base, "/api/settings")
            payload = as_json(raw)
            check(code == 200 and payload["settings"]["output_dir"] == str(tmp / "out"), "Einstellungen geliefert")
            check("git" in payload["tools"], "Werkzeugstatus enthalten")
            code, raw, _ = request(base, "/api/flash/ports")
            check(code == 200 and len(as_json(raw)["ports"]) == 1, "Ports geliefert")

            print("\n[3] Job anlegen und validieren")
            code, raw, _ = request(base, "/api/jobs", method="POST", body={"name": ""})
            check(code == 400, f"ungültiger Job abgelehnt (ist {code})")
            check("error" in as_json(raw), "Fehlermeldung im Body")

            code, raw, _ = request(
                base,
                "/api/jobs",
                method="POST",
                body={
                    "name": "API-Job",
                    "source_type": "local",
                    "source_url": str(project),
                    "builder": "native",
                    "command": 'mkdir -p "$OUT" && cp "$SRC/hello.txt" "$OUT/hello.txt" && cp "$SRC/firmware.bin" "$OUT/"',
                    "flash": {
                        "enabled": True,
                        "command": f"{sys.executable} {flash_script} {{file}} {{port}}",
                    },
                },
            )
            job = as_json(raw)["job"]
            check(code == 201, f"Job angelegt (ist {code})")
            check(job["name"] == "API-Job", "Job-Daten zurückgegeben")
            job_id = job["id"]

            code, raw, _ = request(base, "/api/jobs")
            check(len(as_json(raw)["jobs"]) == 1, "Job in der Liste")

            code, raw, _ = request(
                base, f"/api/jobs/{job_id}", method="PUT", body={"job": {"name": "API-Job 2"}}
            )
            check(as_json(raw)["job"]["name"] == "API-Job 2", "Job aktualisiert")

            print("\n[4] Build über die API")
            code, raw, _ = request(base, f"/api/jobs/{job_id}/run", method="POST", body={})
            run_id = as_json(raw)["run_id"]
            check(code == 202, f"Build gestartet (ist {code})")
            status = wait_status(base, run_id)
            check(status == "success", f"Build erfolgreich (ist {status})")

            code, raw, _ = request(base, f"/api/runs/{run_id}/log?offset=0")
            payload = as_json(raw)
            check("hello.txt" in payload["chunk"] or payload["size"] > 0, "Log lesbar")
            check(payload["run"]["status"] == "success", "Status im Log-Abruf")

            code, raw, _ = request(base, f"/api/runs/{run_id}/artifacts")
            artifacts = as_json(raw)["artifacts"]
            check(
                sorted(art["path"] for art in artifacts) == ["firmware.bin", "hello.txt"],
                f"Artefakte gelistet ({[art['path'] for art in artifacts]})",
            )

            code, raw, headers = request(base, f"/download/{job_id}/{run_id}/artifacts/hello.txt")
            check(code == 200 and raw == b"hallo api\n", "Artefakt herunterladbar")
            check(
                "attachment" in headers.get("Content-Disposition", ""),
                "Download-Header gesetzt",
            )

            code, _, _ = request(base, f"/download/{job_id}/{run_id}/../../etc/passwd")
            check(code in (403, 404), f"Ausbruch beim Download blockiert (ist {code})")

            code, raw, _ = request(base, f"/api/jobs/{job_id}/runs")
            check(len(as_json(raw)["runs"]) == 1, "Verlauf über die API")

            print("\n[5] Flashen über die API")
            code, raw, _ = request(base, f"/api/runs/{run_id}/flash", method="POST", body={})
            flash_id = as_json(raw).get("flash_id")
            check(code == 202 and flash_id, f"Flash gestartet (ist {code})")
            flash = wait_flash(base, flash_id)
            check(flash.get("status") == "success", f"Flash erfolgreich (ist {flash.get('status')})")
            check(flash.get("progress") == 100, f"Fortschritt 100 (ist {flash.get('progress')})")

            code, raw, _ = request(base, f"/api/flash/{flash_id}/log?offset=0")
            payload = as_json(raw)
            check("(100 %)" in payload["chunk"], "Flash-Log enthält Fortschritt")

            print("\n[6] esptool nachinstallieren")
            import app.web as web_module

            fake_installer = tmp / "fake_pip.py"
            fake_installer.write_text(
                '''import sys
from pathlib import Path

target = Path(sys.argv[1])
(target / "bin").mkdir(parents=True, exist_ok=True)
name = sys.argv[2] if len(sys.argv) > 2 else "esptool"
cli = target / "bin" / ("pio" if name == "platformio" else "esptool")
cli.write_text("#!/bin/sh\\nexit 0\\n", encoding="utf-8")
cli.chmod(0o755)
print("Successfully installed esptool-4.8.1")
''',
                encoding="utf-8",
            )
            original_commands = web_module.install_commands
            web_module.install_commands = lambda settings, target, tool="esptool": [
                [sys.executable, str(fake_installer), target, tool]
            ]
            try:
                code, raw, _ = request(base, "/api/tools/esptool/install", method="POST")
                check(code == 202, f"Installation gestartet (ist {code})")

                payload = {}
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    code, raw, _ = request(base, "/api/tools/esptool/install")
                    payload = as_json(raw)
                    if payload["install"]["status"] != "running":
                        break
                    time.sleep(0.1)

                check(
                    payload["install"]["status"] == "success",
                    f"Installation erfolgreich (ist {payload['install']['status']}: {payload['install'].get('error')})",
                )
                check(payload["tools"]["esptool"] is True, "esptool danach erkannt")
                check(
                    str(payload["tools"]["esptool_command"]).endswith("esptool"),
                    f"Kommando gemeldet ({payload['tools'].get('esptool_command')})",
                )
                check(
                    str(payload["install"]["target"]).endswith("pylibs"),
                    f"Zielverzeichnis unter /data ({payload['install']['target']})",
                )
                check(
                    payload["install"].get("mode") in ("wheels", "source"),
                    f"Installationsweg gemeldet ({payload['install'].get('mode')})",
                )
                check(
                    "Successfully installed" in (payload["install"].get("log") or ""),
                    "pip-Ausgabe liegt im Zustand (fuer die Oberflaeche)",
                )
                code, raw, _ = request(base, "/api/jobs")
                jobs_payload = as_json(raw)
                check(
                    jobs_payload["settings"].get("auto_install_flash_tools") is True,
                    "Option erscheint in den Einstellungen",
                )
                check(
                    jobs_payload["settings"].get("default_build_command", "").startswith("pio run"),
                    "Standard-Build-Befehl wird geliefert",
                )
                names = [item["name"] for item in jobs_payload["tools"]["installable"]]
                check(names == ["esptool", "platformio"], f"Werkzeugliste ({names})")

            finally:
                web_module.install_commands = original_commands

            print("\n[6b] PlatformIO nachinstallieren")
            # Installer erneut faken (der finally-Block oben hat zurückgesetzt)
            web_module.install_commands = lambda settings, target, tool="esptool": [
                [sys.executable, str(fake_installer), target, tool]
            ]
            code, raw, _ = request(base, "/api/tools/platformio/install", method="POST")
            check(code == 202, f"Installation gestartet (ist {code})")
            payload = {}
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                code, raw, _ = request(base, "/api/tools/platformio/install")
                payload = as_json(raw)
                if payload["install"]["status"] != "running":
                    break
                time.sleep(0.1)
            check(payload["install"]["status"] == "success", "PlatformIO installiert")
            check(payload["tools"]["platformio"] is True, "pio danach erkannt")
            code, raw, _ = request(base, "/api/tools/unbekannt/install")
            check(code == 404, f"unbekanntes Werkzeug 404 (ist {code})")

            print("\n[6b2] Portliste enthält den Gerätezustand")
            dev = tmp / "dev" / "ttyUSB9"
            dev.write_text("", encoding="utf-8")
            code, raw, _ = request(base, "/api/jobs")
            ports = as_json(raw)["tools"]["serial_ports"]
            entry = next((p for p in ports if p["device"].endswith("ttyUSB9")), None)
            check(entry is not None, f"Testgeraet in der Liste ({[p['device'] for p in ports]})")
            if entry:
                check(entry.get("writable") is True, "writable ist gesetzt (nicht undefined)")
                check("exists" in entry and "problem" in entry, "Zustandsfelder vorhanden")

            print("\n[6c] PlatformIO-Daten zurücksetzen")
            core = tmp / "data" / "platformio"
            (core / "platforms" / "espressif32").mkdir(parents=True, exist_ok=True)
            (core / "packages" / "tool-esptoolpy").mkdir(parents=True, exist_ok=True)
            (core / ".build_station_core").write_text("6.1.14", encoding="utf-8")
            code, raw, _ = request(base, "/api/tools")
            payload = as_json(raw)
            info = payload["tools"]["platformio_core"]
            check(info["cached_version"] == "6.1.14", f"Version im Cache erkannt ({info['cached_version']})")
            check(
                info["reset_hint"] is not None or info["version"] is None,
                "Hinweis gemeldet, wenn Versionen abweichen",
            )

            code, raw, _ = request(base, "/api/tools/platformio/reset", method="POST")
            payload = as_json(raw)
            check(code == 200, f"Zurücksetzen erlaubt (ist {code})")
            check(set(payload["reset"]["removed"]) >= {"platforms", "packages"}, f"gelöscht: {payload['reset']['removed']}")
            check(not (core / "platforms").exists(), "Plattformen entfernt")
            check(core.is_dir(), "Core-Verzeichnis bleibt bestehen")

            saved = settings.platformio_core_dir
            settings.platformio_core_dir = "/etc"
            try:
                code, raw, _ = request(base, "/api/tools/platformio/reset", method="POST")
                check(code == 400, f"Pfad außerhalb /data wird abgelehnt (ist {code})")
            finally:
                settings.platformio_core_dir = saved

            print("\n[6d] Versionsvermerk überschreibt alte Daten nicht")
            original_versions = api._platformio_versions
            api._platformio_versions = lambda: ("6.1.16", None)
            try:
                (core / "platforms" / "espressif32").mkdir(parents=True, exist_ok=True)
                info = api._platformio_core_info()
                check(info["reset_hint"] is not None, "Hinweis bei Daten ohne Vermerk")

                api.note_platformio_version()
                check(
                    not (core / ".build_station_core").exists(),
                    "Start schreibt keinen Vermerk über fremde Daten",
                )
                check(
                    api._platformio_core_info()["reset_hint"] is not None,
                    "Hinweis bleibt nach dem Start erhalten",
                )

                import shutil as _shutil

                _shutil.rmtree(core / "platforms", ignore_errors=True)
                api.note_platformio_version()
                check(
                    (core / ".build_station_core").read_text(encoding="utf-8") == "6.1.16",
                    "leerer Cache wird mit der Version vermerkt",
                )
                check(
                    api._platformio_core_info()["reset_hint"] is None,
                    "kein Hinweis bei passendem, leerem Cache",
                )
            finally:
                api._platformio_versions = original_versions

            print("\n[7] Fehlerfälle")
            code, raw, _ = request(base, "/api/gibt-es-nicht")
            check(code == 404, f"unbekannter Endpunkt 404 (ist {code})")
            code, raw, _ = request(base, "/api/jobs", method="DELETE")
            check(code == 405, f"falsche Methode 405 (ist {code})")
            code, raw, _ = request(base, "/api/jobs", method="POST", body={})
            check(code == 400, "leerer Body ergibt 400")
            code, raw, _ = request(
                base, "/api/jobs", method="POST", body={"name": "X"}, headers={"Content-Type": "text/plain"}
            )
            check(code == 400, "nicht-JSON ergibt 400")

            print("\n[8] Löschen")
            code, raw, _ = request(base, f"/api/jobs/{job_id}?delete_files=1", method="DELETE")
            check(code == 200, f"Job gelöscht (ist {code})")
            check(not (tmp / "out" / job_id).exists(), "Ausgabedateien entfernt")
            code, raw, _ = request(base, "/api/jobs")
            check(as_json(raw)["jobs"] == [], "Liste wieder leer")

        finally:
            server.shutdown()
            server.server_close()

    print("\n=====================================")
    if FAILS:
        print(f"{len(FAILS)} Test(s) fehlgeschlagen:")
        for item in FAILS:
            print(" - " + item)
        return 1
    print("Alle API-Tests erfolgreich")
    return 0


sys.exit(main())
