"use strict";

/* Build Station – Weboberfläche (kein Framework, alle Pfade relativ zum <base>). */

const STATUS_LABEL = {
  idle: "bereit",
  queued: "in Warteschlange",
  running: "läuft",
  success: "erfolgreich",
  failed: "fehlgeschlagen",
  cancelled: "abgebrochen",
  unknown: "unbekannt",
};

const SOURCE_LABEL = {
  git: "Git-Repository",
  archive: "Archiv (Datei oder URL)",
  local: "Lokaler Ordner",
};

const FINAL = ["success", "failed", "cancelled"];

/* Startwerte für das Befehlsfeld – ein Klick ersetzt den Inhalt. */
const COMMAND_PRESETS = [
  {
    id: "pio",
    label: "PlatformIO",
    command: 'pio run && cp .pio/build/*/firmware.bin "$OUT/"',
  },
  {
    id: "arduino",
    label: "arduino-cli",
    command:
      'arduino-cli compile --fqbn esp32:esp32:esp32 --output-dir "$OUT" .',
  },
  {
    id: "cmake",
    label: "CMake/Make",
    command:
      'cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j"$(nproc)" && cp build/*.bin "$OUT/" 2>/dev/null || true',
  },
  {
    id: "npm",
    label: "npm",
    command: 'npm ci && npm run build && cp -r dist/. "$OUT/"',
  },
];

const state = {
  jobs: [],
  settings: null,
  tools: null,
  view: { name: "list" },
  form: null,
  runs: [],
  selectedRun: null,
  artifacts: [],
  installs: {},
  loaded: false,
  lastLoad: 0,
  log: { runId: null, offset: 0, status: null, timer: null },
  flash: { id: null, jobId: null, runId: null, offset: 0, status: null, progress: 0, timer: null },
  toastTimer: null,
};

const $ = (id) => document.getElementById(id);

/* ------------------------------------------------------------------ Helfer */
async function api(path, { method = "GET", body } = {}) {
  const response = await fetch(path, {
    method,
    cache: "no-store",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await response.text();
  let data = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { error: text };
    }
  }
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtTime(ts) {
  if (!ts) return "–";
  try {
    return new Date(ts * 1000).toLocaleString();
  } catch {
    return String(ts);
  }
}

function fmtDuration(seconds) {
  const value = Number(seconds) || 0;
  if (value < 60) return `${value.toFixed(1)} s`;
  return `${Math.floor(value / 60)} min ${Math.round(value % 60)} s`;
}

function fmtSize(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  return `${(value / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function badge(status) {
  const label = STATUS_LABEL[status] || status;
  return `<span class="badge ${esc(status)}">${esc(label)}</span>`;
}

/* Badge mit fester ID – nur in Ansichten mit genau einem Status (Log/Flash). */
function liveBadge(status) {
  const label = STATUS_LABEL[status] || status;
  return `<span id="live-badge" class="badge ${esc(status)}">${esc(label)}</span>`;
}

function showToast(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.remove("hidden");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => toast.classList.add("hidden"), 7000);
}

/* ------------------------------------------------------------------- Laden */
async function loadAll(silent = false, attempt = 0) {
  try {
    const data = await api("api/jobs");
    state.jobs = data.jobs || [];
    state.settings = data.settings || null;
    state.tools = data.tools || null;
    state.loaded = true;
    state.lastLoad = Date.now();
    if (!silent) render();
    else if (state.view.name === "list" || state.view.name === "detail") render();
    maybeDetectInstall();
  } catch (err) {
    /* Der Ingress-Rahmen ist beim ersten Aufruf oft noch nicht bereit –
       deshalb mit wachsender Pause erneut versuchen, statt leer zu bleiben. */
    if (attempt < 5) {
      renderLoading(
        attempt === 0 ? "Verbinde mit dem Add-on …" : "Verbindung wird wiederhergestellt …"
      );
      const wait = Math.min(300 * 2 ** attempt, 4000);
      setTimeout(() => loadAll(silent, attempt + 1), wait);
      return;
    }
    if (!state.loaded) renderLoadError(err.message);
    else showToast(`Laden fehlgeschlagen: ${err.message}`);
  }
}

function jobById(id) {
  return state.jobs.find((job) => job.id === id) || null;
}

/* ----------------------------------------------------------------- Rendern */
function renderLoading(message = "Verbinde mit dem Add-on …") {
  if (state.loaded) return;
  $("view").innerHTML = `<div class="card"><p class="hint">${esc(message)}</p></div>`;
}

function renderLoadError(message) {
  $("view").innerHTML =
    '<div class="card"><h2>Keine Verbindung</h2>' +
    `<p class="hint">${esc(message)}</p>` +
    '<p class="hint">Die Ansicht lädt automatisch nach, sobald das Add-on antwortet.</p>' +
    '<p><button class="primary" data-action="reload">Erneut versuchen</button></p></div>';
}

function render() {
  if (state.settings) $("version").textContent = `v${state.settings.version}`;
  renderBanner();
  renderTools();
  const view = $("view");
  switch (state.view.name) {
    case "form":
      view.innerHTML = renderForm();
      break;
    case "detail":
      view.innerHTML = renderDetail();
      break;
    case "log":
      view.innerHTML = renderLog();
      scrollLog();
      break;
    case "flash":
      view.innerHTML = renderFlash();
      scrollFlash();
      break;
    default:
      view.innerHTML = renderList();
  }
}

function renderBanner() {
  const banner = $("banner");
  const notes = [];
  let action = "";
  let detail = "";
  if (state.tools) {
    if (!state.tools.git) notes.push("git fehlt im Container – Git-Quellen funktionieren nicht.");
    if (!state.tools.docker) notes.push("Docker-CLI fehlt – der Docker-Builder steht nicht bereit.");
    for (const spec of state.tools.installable || []) {
      if (spec.available) continue;
      const install = toolInstall(spec.name);
      const label = spec.label;
      if (install.status === "running") {
        notes.push(`${label} fehlt – Installation läuft (meist unter einer Minute).`);
      } else if (install.status === "failed") {
        notes.push(`${label} fehlt – Installation fehlgeschlagen: ${install.error || "unbekannt"}.`);
        action += `<button class="small" data-action="install-tool" data-tool="${esc(spec.name)}">${esc(label)} erneut installieren</button>`;
      } else {
        notes.push(`${label} fehlt – ${esc(spec.hint || "Werkzeug nicht installiert")}.`);
        action += `<button class="small" data-action="install-tool" data-tool="${esc(spec.name)}">${esc(label)} installieren</button>`;
      }
      if (install.log) {
        detail +=
          `<details class="banner-details"><summary>Ausgabe der Installation (${esc(label)})</summary>` +
          `<pre class="banner-log">${esc(String(install.log).slice(-4000))}</pre></details>`;
      }
    }
    const core = (state.tools.platformio_core || {});
    if (state.tools.platformio && core.reset_hint) {
      notes.push(`PlatformIO: ${core.reset_hint}`);
      action +=
        '<button class="small" data-action="reset-pio">PlatformIO-Daten zurücksetzen</button>';
    }
    if (!state.tools.serial_ports.length) {
      notes.push("Kein serielles Gerät gefunden (USB-Kabel/Adapter prüfen).");
    }
  }
  if (!notes.length) {
    banner.classList.add("hidden");
    return;
  }
  banner.classList.remove("hidden");
  banner.classList.toggle("error", Boolean(state.tools && (!state.tools.git || !state.tools.docker)));
  banner.innerHTML =
    `<div class="banner-row"><span>${notes.map(esc).join(" ")}</span>${action}</div>` + detail;
}

function renderTools() {
  if (!state.tools || !state.settings) return;
  const ports = state.tools.serial_ports.map((port) => port.device).join(", ") || "keine";

  const parts = [`Ablage: ${esc(state.settings.output_dir)}`, `Ports: ${esc(ports)}`];
  parts.push(`git ${state.tools.git ? "ok" : "fehlt"}`);
  parts.push(`docker ${state.tools.docker ? "ok" : "fehlt"}`);
  parts.push(`esptool ${esc(state.tools.esptool_command || "nicht verfügbar")}`);
  parts.push(`pio ${esc(state.tools.platformio_command || "nicht verfügbar")}`);

  for (const spec of state.tools.installable || []) {
    if (spec.available) continue;
    const install = toolInstall(spec.name);
    if (install.status === "running") {
      parts.push(`${esc(spec.label)}: Installation läuft …`);
    } else if (install.status === "success") {
      parts.push(
        `${esc(spec.label)}: installiert (${esc(install.mode || "ok")} → ${esc(install.target || "")})`
      );
    } else {
      parts.push(
        `<button class="small" data-action="install-tool" data-tool="${esc(spec.name)}">${esc(spec.label)} installieren</button>`
      );
    }
  }
  if (state.tools.platformio) {
    parts.push('<button class="small" data-action="reset-pio">PlatformIO zurücksetzen</button>');
  }
  $("foot-tools").innerHTML = parts.join(" · ");
}

function renderMaintenance() {
  if (!state.tools || !state.tools.platformio) return "";
  const core = state.tools.platformio_core || {};
  const version = core.version || "unbekannt";
  const cached = core.cached_version || (core.has_data ? "ohne Vermerk" : "–");
  return `
    <section class="card maintenance">
      <h2>Wartung</h2>
      <p class="hint">
        PlatformIO ${esc(version)} · Daten in <code>${esc(core.core_dir || "")}</code>
        (Vermerk: ${esc(cached)})
      </p>
      ${core.reset_hint ? `<p class="hint">${esc(core.reset_hint)}</p>` : ""}
      <p class="hint">
        Zurücksetzen löscht Plattformen und Toolchains in diesem Ordner; der nächste Build lädt sie
        neu (dauert einige Minuten, braucht Netz).
      </p>
      <p><button class="small" data-action="reset-pio">PlatformIO-Daten zurücksetzen</button></p>
    </section>`;
}

function renderList() {
  if (!state.jobs.length) {
    return `<div class="card empty">
      Noch keine Jobs. Lege einen Job an, um ein Projekt zu kompilieren –
      die Ausgabe landet lokal im Ausgabeverzeichnis und lässt sich direkt flashen.
      <div class="row" style="justify-content:center;margin-top:14px">
        <button class="primary" data-action="new">Ersten Job anlegen</button>
      </div>
    </div>`;
  }

  const cards = state.jobs
    .map((job) => {
      const status = job.active_run_id ? "running" : job.status || "idle";
      const flashable = job.flash && job.flash.enabled;
      return `<article class="card">
        <div class="job-head">
          <div>
            <div class="job-name">${esc(job.name)}</div>
            <div class="job-src">${esc(SOURCE_LABEL[job.source_type] || job.source_type)}: ${esc(job.source_url)}</div>
          </div>
          ${badge(status)}
        </div>
        <div class="meta">
          <span>Builder: ${esc(job.builder)}${job.image ? ` · ${esc(job.image)}` : ""}</span>
          <span>Letzter Lauf: ${esc(fmtTime(job.last_run_at))}${
            job.last_duration != null ? ` (${esc(fmtDuration(job.last_duration))})` : ""
          }</span>
          <span>Flashen: ${flashable ? `aktiv${job.flash.auto_after_build ? " (automatisch)" : ""}` : "aus"}</span>
          ${job.last_error ? `<span style="color:var(--err)">${esc(job.last_error)}</span>` : ""}
        </div>
        <div class="row" style="margin-top:12px">
          <button class="primary small" data-action="run" data-job="${job.id}" ${
            job.active_run_id ? "disabled" : ""
          }>Build starten</button>
          ${
            flashable
              ? `<button class="small" data-action="run-flash" data-job="${job.id}" ${
                  job.active_run_id ? "disabled" : ""
                } title="Build starten und danach flashen">Build + Flashen</button>`
              : ""
          }
          <button class="small" data-action="logs" data-job="${job.id}" data-run="${
            job.last_run_id || ""
          }">Log</button>
          <button class="small" data-action="detail" data-job="${job.id}">Verlauf</button>
          <button class="small" data-action="edit" data-job="${job.id}">Bearbeiten</button>
          <button class="small danger" data-action="delete" data-job="${job.id}">Löschen</button>
        </div>
      </article>`;
    })
    .join("");

  return `<div class="jobs">${cards}</div>${renderMaintenance()}`;
}

function renderForm() {
  const form = state.form;
  const isNew = !form.id;
  const docker = form.builder === "docker";
  const ports = (state.tools && state.tools.serial_ports) || [];
  const knownPorts = ports.map((port) => port.device);
  /* Nur eine ausdrückliche Absage der API wird angezeigt – fehlende Angaben
     (undefined) sind kein Problem und wurden früher fälschlich als
     "nicht beschreibbar" gerendert. */
  const portNote = (port) => (port.problem ? ` (${port.problem})` : "");
  const portOptions = [`<option value="auto">automatisch</option>`]
    .concat(
      ports.map(
        (port) =>
          `<option value="${esc(port.device)}" ${
            form.flash.port === port.device ? "selected" : ""
          }>${esc(port.device)}${esc(portNote(port))}</option>`
      )
    )
    .concat(
      form.flash.port !== "auto" && !knownPorts.includes(form.flash.port)
        ? [
            `<option value="${esc(form.flash.port)}" selected>${esc(
              form.flash.port
            )} (nicht verbunden)</option>`,
          ]
        : []
    )
    .join("");

  return `<form class="card" id="job-form">
    <h2>${isNew ? "Neuer Job" : `Job bearbeiten: ${esc(form.name)}`}</h2>

    <div class="grid2">
      <label class="field"><span>Name</span>
        <input type="text" name="name" value="${esc(form.name)}" maxlength="80" required placeholder="ESPHome Garage">
      </label>
      <label class="field"><span>Quelle</span>
        <select name="source_type">
          ${Object.entries(SOURCE_LABEL)
            .map(
              ([key, label]) =>
                `<option value="${key}" ${form.source_type === key ? "selected" : ""}>${label}</option>`
            )
            .join("")}
        </select>
      </label>
    </div>

    <label class="field"><span>${
      form.source_type === "git"
        ? "Repository-URL"
        : form.source_type === "archive"
          ? "Archiv-URL oder Datei (auch /share/… und file://)"
          : "Lokaler Pfad (relativ zu /config)"
    }</span>
      <input type="text" name="source_url" value="${esc(form.source_url)}" required
        placeholder="${
          form.source_type === "git" ? "https://github.com/owner/project.git" : "/share/inputs/projekt.zip"
        }">
    </label>

    <div class="grid3">
      <label class="field"><span>Branch / Tag</span>
        <input type="text" name="ref" value="${esc(form.ref || "")}" placeholder="main">
      </label>
      <label class="field"><span>Unterverzeichnis</span>
        <input type="text" name="subdir" value="${esc(form.subdir || "")}" placeholder="firmware">
      </label>
      <label class="field"><span>Timeout (Sekunden)</span>
        <input type="number" name="timeout" min="10" max="86400" value="${esc(form.timeout)}">
      </label>
    </div>

    <fieldset>
      <legend>Build</legend>
      <div class="grid3">
        <label class="field"><span>Builder</span>
          <select name="builder">
            <option value="native" ${!docker ? "selected" : ""}>Im Add-on (Toolchain)</option>
            <option value="docker" ${docker ? "selected" : ""}>Docker-Container</option>
          </select>
        </label>
        <label class="field"><span>Docker-Image</span>
          <input type="text" name="image" value="${esc(form.image || "")}" placeholder="node:20-alpine" ${
            docker ? "" : "disabled"
          }>
        </label>
        <label class="field"><span>Docker-Netzwerk</span>
          <input type="text" name="network" value="${esc(form.network || "bridge")}" ${
            docker ? "" : "disabled"
          }>
        </label>
      </div>
      <label class="field"><span>Build-Befehl</span>
        <textarea name="command" placeholder='pio run && cp .pio/build/*/firmware.bin "$OUT/"'>${esc(
          form.command
        )}</textarea>
      </label>
      <div class="presets">
        <span class="presets-label">Vorlage:</span>
        ${COMMAND_PRESETS.map(
          (preset) =>
            `<button type="button" class="small" data-action="preset" data-preset="${esc(preset.id)}">${esc(preset.label)}</button>`
        ).join("")}
      </div>
      <div class="hint">
        Platzhalter: <code>$SRC</code> Projektordner, <code>$OUT</code> Zielordner für Artefakte
        (im Container <code>/src</code> und <code>/out</code>). Alles in <code>$OUT</code> wird
        gespeichert und kann geflasht werden.
      </div>
      <label class="field" style="margin-top:12px"><span>Umgebungsvariablen (KEY=WERT je Zeile)</span>
        <textarea name="env">${esc(envToText(form.env))}</textarea>
      </label>
      <div class="grid2">
        <label class="field"><span>Läufe aufbewahren</span>
          <input type="number" name="keep_runs" min="1" max="100" value="${esc(form.keep_runs)}">
        </label>
        <div class="check" style="margin-top:24px">
          <input type="checkbox" name="enabled" id="f-enabled" ${form.enabled ? "checked" : ""}>
          <label for="f-enabled">Job aktiv</label>
        </div>
      </div>
    </fieldset>

    <fieldset>
      <legend>Flashen</legend>
      <div class="check">
        <input type="checkbox" name="flash_enabled" id="f-flash" ${form.flash.enabled ? "checked" : ""}>
        <label for="f-flash">Nach dem Build flashen erlauben</label>
      </div>
      <div class="check">
        <input type="checkbox" name="auto_after_build" id="f-auto" ${
          form.flash.auto_after_build ? "checked" : ""
        }>
        <label for="f-auto">Automatisch nach jedem erfolgreichen Build flashen</label>
      </div>
      <div class="grid2" style="margin-top:10px">
        <label class="field"><span>Port</span>
          <select name="port">${portOptions}</select>
        </label>
        <label class="field"><span>Eigener Pfad (überschreibt die Auswahl)</span>
          <input type="text" name="port_manual" value="${esc(
            form.flash.port && form.flash.port !== "auto" && !knownPorts.includes(form.flash.port)
              ? form.flash.port
              : ""
          )}" placeholder="/dev/ttyUSB0">
        </label>
        <label class="field"><span>Artefakt (leer = automatisch)</span>
          <input type="text" name="artifact" value="${esc(
            form.flash.artifact === "auto" ? "" : form.flash.artifact
          )}" placeholder="firmware.bin">
        </label>
      </div>
      <div class="grid3">
        <label class="field"><span>Offset</span>
          <input type="text" name="offset" value="${esc(form.flash.offset)}" placeholder="0x0">
        </label>
        <label class="field"><span>Baudrate</span>
          <input type="number" name="baud" min="9600" max="2000000" value="${esc(form.flash.baud)}">
        </label>
        <div class="check" style="margin-top:24px">
          <input type="checkbox" name="erase" id="f-erase" ${form.flash.erase ? "checked" : ""}>
          <label for="f-erase">Vorher Flash löschen</label>
        </div>
      </div>
      <label class="field"><span>Eigenes Flash-Kommando (optional, sonst esptool)</span>
        <textarea name="flash_command" placeholder='avrdude -p atmega328p -c arduino -P {port} -U flash:w:{file}:i'>${esc(
          form.flash.command
        )}</textarea>
      </label>
      <div class="hint">
        Platzhalter: <code>{file}</code>, <code>{port}</code>, <code>{offset}</code>, <code>{baud}</code>.
        Ohne eigenes Kommando wird <code>esptool</code> mit <code>write_flash</code> verwendet.
      </div>
    </fieldset>

    <div class="row end">
      <button type="button" data-action="back">Abbrechen</button>
      <button type="submit" class="primary">Speichern</button>
    </div>
  </form>`;
}

function renderDetail() {
  const job = jobById(state.view.jobId);
  if (!job) return `<div class="card empty">Job nicht gefunden.</div>`;
  const status = job.active_run_id ? "running" : job.status || "idle";
  const ports = (state.tools && state.tools.serial_ports) || [];

  const runs = state.runs.length
    ? state.runs
        .map(
          (run) => `<tr class="${state.selectedRun === run.run_id ? "selected" : ""}">
            <td class="mono">${esc(run.run_id)}</td>
            <td>${badge(run.status || "unknown")}</td>
            <td>${esc(fmtTime(run.started))}</td>
            <td>${run.duration != null ? esc(fmtDuration(run.duration)) : "–"}</td>
            <td>${run.artifact_count ?? 0}</td>
            <td class="row">
              <button class="small" data-action="logs" data-job="${job.id}" data-run="${run.run_id}">Log</button>
              <button class="small" data-action="select-run" data-job="${job.id}" data-run="${run.run_id}">Artefakte</button>
              ${
                job.flash.enabled
                  ? `<button class="small" data-action="flash" data-job="${job.id}" data-run="${run.run_id}">Flashen</button>`
                  : ""
              }
            </td>
          </tr>`
        )
        .join("")
    : "";

  const artifacts = state.artifacts.length
    ? `<table>
        <thead><tr><th>Datei</th><th>Größe</th><th></th></tr></thead>
        <tbody>${state.artifacts
          .map(
            (artifact) => `<tr>
              <td class="mono">${esc(artifact.path)}</td>
              <td>${esc(fmtSize(artifact.size))}</td>
              <td class="row">
                <a class="btn small" href="download/${esc(job.id)}/${esc(state.selectedRun)}/artifacts/${artifact.path
              .split("/")
              .map(encodeURIComponent)
              .join("/")}">Download</a>
                ${
                  job.flash.enabled &&
                  [".bin", ".hex", ".uf2", ".elf", ".img"].includes(
                    `.${artifact.path.split(".").pop().toLowerCase()}`
                  )
                    ? `<button class="small" data-action="flash" data-job="${job.id}" data-run="${state.selectedRun}" data-artifact="${esc(artifact.path)}">Flashen</button>`
                    : ""
                }
              </td>
            </tr>`
          )
          .join("")}</tbody>
      </table>`
    : `<div class="hint">Lauf auswählen, um Artefakte zu sehen.</div>`;

  return `<div class="card">
      <div class="job-head">
        <div>
          <div class="job-name">${esc(job.name)}</div>
          <div class="job-src">${esc(SOURCE_LABEL[job.source_type] || job.source_type)}: ${esc(
            job.source_url
          )}${job.ref ? ` @ ${esc(job.ref)}` : ""}</div>
        </div>
        ${badge(status)}
      </div>
      <div class="meta">
        <span>Befehl: <code>${esc(job.command)}</code></span>
        <span>Läufe: ${job.run_count} · aufbewahrt: ${job.keep_runs} · Ports: ${
          ports.map((port) => esc(port.device)).join(", ") || "keine"
        }</span>
      </div>
      <div class="row" style="margin-top:12px">
        <button class="primary small" data-action="run" data-job="${job.id}" ${
          job.active_run_id ? "disabled" : ""
        }>Build starten</button>
        ${
          job.flash.enabled
            ? `<button class="small" data-action="run-flash" data-job="${job.id}" ${
                job.active_run_id ? "disabled" : ""
              }>Build + Flashen</button>`
            : ""
        }
        <button class="small" data-action="edit" data-job="${job.id}">Bearbeiten</button>
        <button class="small danger" data-action="delete" data-job="${job.id}">Löschen</button>
      </div>
    </div>

    <div class="card">
      <h2>Verlauf</h2>
      ${
        state.runs.length
          ? `<table><thead><tr><th>Lauf</th><th>Status</th><th>Start</th><th>Dauer</th><th>Dateien</th><th></th></tr></thead>
             <tbody>${runs}</tbody></table>`
          : `<div class="hint">Noch keine Läufe.</div>`
      }
    </div>

    <div class="card">
      <h2>Artefakte${state.selectedRun ? ` – ${esc(state.selectedRun)}` : ""}</h2>
      ${artifacts}
      ${
        state.selectedRun
          ? `<div class="row" style="margin-top:10px">
               <a class="btn small" href="download/${esc(job.id)}/${esc(state.selectedRun)}/build.log">build.log</a>
               <a class="btn small" href="download/${esc(job.id)}/${esc(state.selectedRun)}/meta.json">meta.json</a>
             </div>`
          : ""
      }
    </div>`;
}

function renderLog() {
  const run = state.view.run || {};
  const status = run.status || "unknown";
  const active = !FINAL.includes(status);
  return `<div class="card">
    <div class="job-head">
      <div>
        <div class="job-name">${esc(state.view.jobName || "Build-Log")}</div>
        <div class="job-src">Lauf ${esc(state.view.runId)}</div>
      </div>
      ${liveBadge(status)}
    </div>
    <div class="row" style="margin-top:12px">
      ${
        active
          ? `<button class="small danger" data-action="cancel" data-run="${esc(state.view.runId)}">Abbrechen</button>`
          : `<button class="small" data-action="detail" data-job="${esc(state.view.jobId)}">Zum Verlauf</button>`
      }
      <span class="spacer"></span>
      <button class="small" data-action="scroll-log">Ans Ende</button>
    </div>
    ${run.error ? `<p class="hint" style="color:var(--err)">${esc(run.error)}</p>` : ""}
    <pre class="log" id="log-out"></pre>
  </div>`;
}

function renderFlash() {
  const flash = state.flash;
  const status = flash.status || "queued";
  const active = !FINAL.includes(status);
  return `<div class="card">
    <div class="job-head">
      <div>
        <div class="job-name">Flashen</div>
        <div class="job-src">Vorgang ${esc(flash.id || "–")}</div>
      </div>
      ${liveBadge(status)}
    </div>
    <div style="margin:14px 0 6px" class="row">
      <div class="bar ${status === "success" ? "done" : status === "failed" ? "fail" : ""}" style="flex:1 1 auto">
        <i id="flash-bar" style="width:${Number(flash.progress) || 0}%"></i>
      </div>
      <strong id="flash-pct">${Number(flash.progress) || 0} %</strong>
    </div>
    <div class="row">
      ${active ? `<button class="small danger" data-action="flash-cancel" data-flash="${esc(flash.id)}">Abbrechen</button>` : ""}
      <button class="small" data-action="detail" data-job="${esc(flash.jobId || "")}">Zum Verlauf</button>
      <span class="spacer"></span>
      <button class="small" data-action="scroll-flash">Ans Ende</button>
    </div>
    <pre class="log" id="flash-out" style="margin-top:12px"></pre>
  </div>`;
}

function scrollLog() {
  const out = $("log-out");
  if (out) out.scrollTop = out.scrollHeight;
}

function scrollFlash() {
  const out = $("flash-out");
  if (out) out.scrollTop = out.scrollHeight;
}

function appendLines(containerId, chunk, sticky) {
  const out = $(containerId);
  if (!out) return;
  const nearBottom = out.scrollHeight - out.scrollTop - out.clientHeight < 60;
  for (const line of chunk.split("\n")) {
    if (line === "") continue;
    const span = document.createElement("span");
    if (line.startsWith("$ ")) span.className = "cmd";
    else if (/fehler|error/i.test(line)) span.className = "err";
    else if (/erfolgreich|success/i.test(line)) span.className = "ok";
    span.textContent = `${line}\n`;
    out.appendChild(span);
  }
  if (nearBottom || sticky) out.scrollTop = out.scrollHeight;
}

/* ------------------------------------------------------------------ Polling */
function stopLogPolling() {
  if (state.log.timer) clearInterval(state.log.timer);
  state.log.timer = null;
}

function startLogPolling(runId) {
  stopLogPolling();
  state.log = { runId, offset: 0, status: null, timer: null };
  const tick = async () => {
    try {
      const data = await api(`api/runs/${runId}/log?offset=${state.log.offset}`);
      state.log.offset = data.offset;
      if (data.chunk) appendLines("log-out", data.chunk, false);
      const run = data.run || {};
      state.view.run = run;
      const badgeEl = document.getElementById("live-badge");
      if (badgeEl) {
        badgeEl.className = `badge ${run.status}`;
        badgeEl.textContent = STATUS_LABEL[run.status] || run.status;
      }
      if (FINAL.includes(run.status)) {
        stopLogPolling();
        loadAll(true);
      }
    } catch (err) {
      stopLogPolling();
      showToast(err.message);
    }
  };
  tick();
  state.log.timer = setInterval(tick, 800);
}

function stopFlashPolling() {
  if (state.flash.timer) clearInterval(state.flash.timer);
  state.flash.timer = null;
}

function startFlashPolling(flashId) {
  stopFlashPolling();
  state.flash = {
    id: flashId,
    jobId: state.view.jobId,
    runId: state.view.runId,
    offset: 0,
    status: null,
    progress: 0,
    timer: null,
  };
  const tick = async () => {
    try {
      const data = await api(`api/flash/${flashId}/log?offset=${state.flash.offset}`);
      state.flash.offset = data.offset;
      const flash = data.flash || {};
      state.flash.status = flash.status;
      state.flash.progress = flash.progress || 0;
      if (data.chunk) appendLines("flash-out", data.chunk, false);
      const bar = $("flash-bar");
      const pct = $("flash-pct");
      if (bar) bar.style.width = `${state.flash.progress}%`;
      if (pct) pct.textContent = `${state.flash.progress} %`;
      const badgeEl = document.getElementById("live-badge");
      if (badgeEl) {
        badgeEl.className = `badge ${flash.status}`;
        badgeEl.textContent = STATUS_LABEL[flash.status] || flash.status;
      }
      if (FINAL.includes(flash.status)) {
        stopFlashPolling();
        if (flash.error) showToast(`Flashen: ${flash.error}`);
      }
    } catch (err) {
      stopFlashPolling();
      showToast(err.message);
    }
  };
  tick();
  state.flash.timer = setInterval(tick, 800);
}

/* ------------------------------------------------------------------ Formular */
function envToText(env) {
  if (!env) return "";
  return Object.entries(env)
    .map(([key, value]) => `${key}=${value}`)
    .join("\n");
}

function textToEnv(text) {
  const env = {};
  String(text)
    .split("\n")
    .forEach((line) => {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith("#") || !trimmed.includes("=")) return;
      const index = trimmed.indexOf("=");
      const key = trimmed.slice(0, index).trim();
      if (key) env[key] = trimmed.slice(index + 1).trim();
    });
  return env;
}

function openForm(job) {
  stopLogPolling();
  stopFlashPolling();
  state.form = job
    ? JSON.parse(JSON.stringify(job))
    : {
        name: "",
        source_type: "git",
        source_url: "",
        ref: "",
        subdir: "",
        builder: "native",
        image: "",
        command:
          (state.settings && state.settings.default_build_command) ||
          COMMAND_PRESETS[0].command,
        network: "bridge",
        env: {},
        timeout: (state.settings && state.settings.default_timeout) || 900,
        keep_runs: (state.settings && state.settings.default_keep_runs) || 5,
        enabled: true,
        flash: {
          enabled: false,
          artifact: "auto",
          port: "auto",
          offset: "0x0",
          baud: (state.settings && state.settings.default_baud) || 460800,
          erase: false,
          auto_after_build: false,
          command: "",
        },
      };
  if (!state.form.flash) {
    state.form.flash = {
      enabled: false,
      artifact: "auto",
      port: "auto",
      offset: "0x0",
      baud: 460800,
      erase: false,
      auto_after_build: false,
      command: "",
    };
  }
  state.view = { name: "form" };
  render();
}

function collectForm(formEl) {
  const value = (name) => {
    const field = formEl.querySelector(`[name="${name}"]`);
    return field ? field.value.trim() : "";
  };
  const checked = (name) => {
    const field = formEl.querySelector(`[name="${name}"]`);
    return Boolean(field && field.checked);
  };
  return {
    name: value("name"),
    source_type: value("source_type"),
    source_url: value("source_url"),
    ref: value("ref") || null,
    subdir: value("subdir") || null,
    builder: value("builder"),
    image: value("image") || null,
    command: value("command"),
    network: value("network") || "bridge",
    env: textToEnv(value("env")),
    timeout: Number(value("timeout") || 900),
    keep_runs: Number(value("keep_runs") || 5),
    enabled: checked("enabled"),
    flash: {
      enabled: checked("flash_enabled"),
      artifact: value("artifact") || "auto",
      port: (value("port_manual") || "").trim() || value("port") || "auto",
      offset: value("offset") || "0x0",
      baud: Number(value("baud") || 460800),
      erase: checked("erase"),
      auto_after_build: checked("auto_after_build"),
      command: value("flash_command"),
    },
  };
}

async function saveForm(formEl) {
  const payload = collectForm(formEl);
  try {
    if (state.form.id) await api(`api/jobs/${state.form.id}`, { method: "PUT", body: payload });
    else await api("api/jobs", { method: "POST", body: payload });
    state.view = { name: "list" };
    await loadAll();
  } catch (err) {
    showToast(err.message);
  }
}

/* ------------------------------------------------------------------ Aktionen */
async function openDetail(jobId) {
  stopLogPolling();
  stopFlashPolling();
  state.view = { name: "detail", jobId };
  state.selectedRun = null;
  state.artifacts = [];
  render();
  try {
    const data = await api(`api/jobs/${jobId}/runs`);
    state.runs = data.runs || [];
  } catch (err) {
    state.runs = [];
    showToast(err.message);
  }
  render();
}

async function openLog(jobId, runId) {
  stopFlashPolling();
  const job = jobById(jobId);
  state.view = { name: "log", jobId, runId, jobName: job ? job.name : "Build-Log", run: {} };
  render();
  startLogPolling(runId);
}

async function startBuild(jobId, flashAfter) {
  try {
    const data = await api(`api/jobs/${jobId}/run`, {
      method: "POST",
      body: flashAfter ? { flash_after: true } : {},
    });
    await openLog(jobId, data.run_id);
    loadAll(true);
  } catch (err) {
    showToast(err.message);
  }
}

async function selectRun(jobId, runId) {
  state.selectedRun = runId;
  state.view = { name: "detail", jobId };
  try {
    const data = await api(`api/runs/${runId}/artifacts`);
    state.artifacts = data.artifacts || [];
  } catch (err) {
    state.artifacts = [];
    showToast(err.message);
  }
  render();
}

async function flashRun(jobId, runId, artifact) {
  try {
    const body = artifact ? { artifact } : {};
    const data = await api(`api/runs/${runId}/flash`, { method: "POST", body });
    state.view = { name: "flash", jobId, runId };
    render();
    startFlashPolling(data.flash_id);
  } catch (err) {
    showToast(err.message);
  }
}

async function deleteJob(jobId) {
  const job = jobById(jobId);
  if (!job) return;
  if (!confirm(`Job "${job.name}" inklusive aller Ausgaben löschen?`)) return;
  try {
    await api(`api/jobs/${jobId}?delete_files=1`, { method: "DELETE" });
    state.view = { name: "list" };
    await loadAll();
  } catch (err) {
    showToast(err.message);
  }
}

/* ------------------------------------------------------- Werkzeuge nachinstallieren */
function toolInstall(name) {
  return state.installs[name] || {};
}

/* Beim Laden prüfen, ob schon eine (automatische) Installation läuft. */
async function maybeDetectInstall() {
  if (!state.tools || !state.settings) return;
  const specs = state.tools.installable || [];
  for (const spec of specs) {
    const known = state.installs[spec.name];
    if (spec.available || (known && (known.probed || known.status))) continue;
    state.installs[spec.name] = { ...(known || {}), probed: true };
    try {
      const data = await api(`api/tools/${spec.name}/install`);
      const timer = (known && known.timer) || null;
      state.installs[spec.name] = { ...(data.install || {}), probed: true, timer };
      state.tools = data.tools || state.tools;
      if (data.install && data.install.status === "running") pollTool(spec.name);
    } catch {
      /* ältere API ohne Installationsendpunkt */
    }
  }
  render();
}

async function installTool(name) {
  try {
    const data = await api(`api/tools/${name}/install`, { method: "POST" });
    state.installs[name] = { ...(data.install || {}), timer: null, probed: true };
    state.tools = data.tools || state.tools;
    render();
    pollTool(name);
  } catch (err) {
    showToast(err.message);
  }
}

async function resetPlatformio() {
  const ask =
    typeof window !== "undefined" && typeof window.confirm === "function"
      ? window.confirm(
          "PlatformIO-Daten löschen? Plattformen und Toolchains werden beim nächsten Build neu geladen (dauert einige Minuten)."
        )
      : true;
  if (!ask) return;
  try {
    const data = await api("api/tools/platformio/reset", { method: "POST" });
    state.tools = data.tools || state.tools;
    showToast("PlatformIO-Daten gelöscht – der nächste Build lädt sie neu.");
    render();
  } catch (err) {
    showToast(err.message);
  }
}

function pollTool(name) {
  const current = state.installs[name] || {};
  if (current.timer) clearInterval(current.timer);
  const tick = async () => {
    try {
      const data = await api(`api/tools/${name}/install`);
      const timer = (state.installs[name] || {}).timer;
      state.installs[name] = { ...(data.install || {}), probed: true, timer };
      state.tools = data.tools || state.tools;
      const install = state.installs[name];
      if (!install || install.status !== "running") {
        if (install && install.timer) clearInterval(install.timer);
        if (state.installs[name]) state.installs[name].timer = null;
        await loadAll(true);
        if (install && install.status === "success") {
          showToast(`${install.label || name} installiert.`);
        } else if (install) {
          showToast(`Installation fehlgeschlagen: ${install.error || "unbekannt"}`);
        }
        return;
      }
      render();
    } catch (err) {
      const install = state.installs[name];
      if (install && install.timer) clearInterval(install.timer);
      if (install) install.timer = null;
      showToast(err.message);
    }
  };
  tick();
  const timer = setInterval(tick, 1500);
  state.installs[name] = { ...(state.installs[name] || {}), timer };
}

/* -------------------------------------------------------------------- Events */
document.addEventListener("click", async (event) => {
  const target = event.target.closest("[data-action]");
  if (!target) return;
  const action = target.dataset.action;
  const jobId = target.dataset.job;
  const runId = target.dataset.run;

  switch (action) {
    case "new":
      openForm(null);
      break;
    case "edit":
      openForm(jobById(jobId));
      break;
    case "back":
      stopLogPolling();
      stopFlashPolling();
      state.view = { name: "list" };
      loadAll();
      break;
    case "detail":
      openDetail(jobId);
      break;
    case "logs":
      if (runId) openLog(jobId, runId);
      else showToast("Für diesen Job gibt es noch keinen Lauf.");
      break;
    case "run":
      startBuild(jobId, false);
      break;
    case "run-flash":
      startBuild(jobId, true);
      break;
    case "cancel":
      try {
        await api(`api/runs/${runId}/cancel`, { method: "POST" });
      } catch (err) {
        showToast(err.message);
      }
      break;
    case "select-run":
      selectRun(jobId, runId);
      break;
    case "flash":
      flashRun(jobId, runId, target.dataset.artifact);
      break;
    case "flash-cancel":
      try {
        await api(`api/flash/${state.flash.id}/cancel`, { method: "POST" });
      } catch (err) {
        showToast(err.message);
      }
      break;
    case "delete":
      deleteJob(jobId);
      break;
    case "scroll-log":
      scrollLog();
      break;
    case "scroll-flash":
      scrollFlash();
      break;
    case "preset": {
      const preset = COMMAND_PRESETS.find((item) => item.id === target.dataset.preset);
      const field = document.querySelector('textarea[name="command"]');
      if (preset && field) {
        field.value = preset.command;
        field.focus();
      }
      break;
    }
    case "reset-pio":
      resetPlatformio();
      break;
    case "reload":
      state.loaded = false;
      renderLoading();
      loadAll();
      break;
    case "install-tool":
      installTool(target.dataset.tool);
      break;
    default:
      break;
  }
});

document.addEventListener("submit", (event) => {
  if (event.target.id !== "job-form") return;
  event.preventDefault();
  saveForm(event.target);
});

document.addEventListener("change", (event) => {
  const form = event.target.closest("#job-form");
  if (!form || !state.form) return;
  const name = event.target.name;
  if (name === "builder" || name === "source_type") {
    state.form = { ...state.form, ...collectForm(form) };
    render();
  }
});

$("btn-new").addEventListener("click", () => openForm(null));
$("btn-refresh").addEventListener("click", () => loadAll());

window.addEventListener("beforeunload", () => {
  stopLogPolling();
  stopFlashPolling();
});

/* Erster Aufruf: sofort etwas anzeigen und bei Fehlversuchen nachfassen. */
renderLoading();
loadAll();

/* Wird der Tab/Ingress-Rahmen sichtbar, veraltete Daten nachladen. */
function refreshIfStale() {
  if (!state.loaded) loadAll();
  else if (Date.now() - (state.lastLoad || 0) > 15000 && state.view.name === "list") loadAll(true);
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") refreshIfStale();
});
window.addEventListener("pageshow", refreshIfStale);
window.addEventListener("focus", refreshIfStale);

setInterval(() => {
  if (state.view.name === "list") loadAll(true);
}, 15000);
