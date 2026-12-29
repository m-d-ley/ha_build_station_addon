#!/bin/sh
# Startet die Weboberfläche. Optionen liest die App selbst aus /data/options.json.
set -e
exec python3 -m app.web
