/* Prüft den Erststart der Oberfläche ohne Browser: erster Abruf scheitert,
   danach antwortet die API. Die Ansicht muss sich selbst füllen. */
const fs = require("fs");
const vm = require("vm");

const IDS = ["view", "banner", "foot-tools", "version", "toast", "btn-new", "btn-refresh"];
const elements = {};
for (const id of IDS) {
  elements[id] = {
    id,
    innerHTML: "",
    textContent: "",
    dataset: {},
    classList: { add() {}, remove() {}, toggle() {} },
    addEventListener() {},
    focus() {},
  };
}

let calls = 0;
const payload = {
  jobs: [
    {
      id: "job-1",
      name: "n2k_mqtt2_gateway",
      source_type: "git",
      source_url: "https://example.invalid/x.git",
      builder: "native",
      enabled: true,
      runs: [],
      flash: { enabled: false },
    },
  ],
  settings: {
    version: "1.0.6",
    output_dir: "/share/build_station",
    flash_enabled: true,
    default_build_command: 'pio run && cp .pio/build/*/firmware.bin "$OUT/"',
  },
  tools: {
    git: true,
    docker: true,
    esptool: true,
    esptool_command: "/opt/flashtools/bin/esptool",
    platformio: true,
    platformio_command: "/opt/pio/bin/pio",
    platformio_core: {
      core_dir: "/data/platformio",
      version: "6.1.16",
      cached_version: null,
      has_data: true,
      reset_hint: "PlatformIO-Daten liegen ohne Versionsvermerk vor.",
    },
    installable: [],
    serial_ports: [
      { device: "/dev/ttyUSB0", label: "ttyUSB0", exists: true, writable: true, problem: null },
      { device: "/dev/ttyS0", label: "ttyS0", exists: false, writable: false, problem: "im Container nicht vorhanden" },
    ],
  },
};

const sandbox = {
  console,
  setTimeout,
  clearTimeout,
  setInterval: () => 0,
  clearInterval: () => {},
  Date,
  JSON,
  Math,
  Number,
  String,
  Boolean,
  RegExp,
  Promise,
  Error,
  fetch: async (path) => {
    calls += 1;
    if (calls <= 2) throw new Error("Ingress noch nicht bereit");
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify(payload),
    };
  },
  document: {
    getElementById: (id) => elements[id] || null,
    addEventListener() {},
    querySelector: () => null,
    visibilityState: "visible",
  },
  window: { addEventListener() {} },
};
sandbox.window = sandbox;
sandbox.addEventListener = () => {};

const appJs = require("path").join(__dirname, "..", "build_station", "app", "static", "app.js");
const code = fs.readFileSync(appJs, "utf8");
vm.createContext(sandbox);
vm.runInContext(code, sandbox);

setTimeout(() => {
  const html = elements["view"].innerHTML;
  const okRender = html.includes("n2k_mqtt2_gateway");
  const okRetry = calls >= 3;
  const okVersion = elements["version"].textContent === "v1.0.6";
  const okReset =
    html.includes("PlatformIO-Daten zurücksetzen") && html.includes("Wartung");

  /* Formular öffnen: Geräte ohne Problem dürfen NICHT als "nicht beschreibbar" erscheinen. */
  sandbox.openForm(null);
  const formHtml = elements["view"].innerHTML;
  const okPorts =
    formHtml.includes("/dev/ttyUSB0") &&
    !formHtml.includes("/dev/ttyUSB0 (nicht") &&
    formHtml.includes("im Container nicht vorhanden");
  console.log(`  ${okPorts ? "ok  " : "FAIL"} Portliste ohne falsche Warnung`);
  if (!okPorts) process.exitCode = 1;
  console.log(`  ${okReset ? "ok  " : "FAIL"} Zurücksetzen ist auf der Startseite erreichbar`);
  if (!okReset) process.exitCode = 1;
  console.log(`  ${okRetry ? "ok  " : "FAIL"} Wiederholung nach Fehlversuch (${calls} Abrufe)`);
  console.log(`  ${okVersion ? "ok  " : "FAIL"} Version gesetzt (${elements["version"].textContent})`);
  console.log(`  ${okRender ? "ok  " : "FAIL"} Liste gerendert (${html.length} Zeichen)`);
  process.exit(okRender && okRetry && okVersion && okReset && okPorts ? 0 : 1);
}, 2500);
