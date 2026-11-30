/*
 * Le studio dans une fenêtre. Electron ne remplace que le lanceur (backend/studio/__main__.py, `start`) :
 * il démarre l'API et le worker, attend qu'ils répondent, ouvre une fenêtre sur http://127.0.0.1:<port> et
 * arrête tout à la fermeture. L'interface et le serveur sont ceux du dépôt, inchangés.
 *
 * Prototype : Python vient du .venv du dépôt et les données de data/ (ou de STUDIO_PYTHON, STUDIO_DATA_DIR).
 *
 *   cd desktop && npm install && npm start
 */
const { app, BrowserWindow, Menu, dialog, shell, session } = require("electron");
const { spawn, execFile, execFileSync } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

const ROOT = path.resolve(__dirname, "..");
const BACKEND = path.join(ROOT, "backend");
const WINDOWS = process.platform === "win32";
const PYTHON = process.env.STUDIO_PYTHON
  || path.join(ROOT, ".venv", WINDOWS ? "Scripts" : "bin", WINDOWS ? "python.exe" : "python");
const DATA_DIR = process.env.STUDIO_DATA_DIR || path.join(ROOT, "data");
const PORT = Number(process.env.STUDIO_PORT) || 4400;
// le worker refusé parce qu'un studio tourne déjà sur ce dossier (backend/studio/core/datalock.py)
const BUSY_EXIT = 75;
const START_TIMEOUT = 90_000;
const STOP_GRACE = 5_000;

const FR = (app.getLocale() || "").startsWith("fr");
const T = FR ? {
  starting: "Démarrage du studio…",
  already: "Le studio tourne déjà",
  alreadyDetail: "Un studio utilise déjà ce dossier de données (dans un terminal, ou une autre fenêtre) :\n{dir}\n\nFerme-le avant d'ouvrir celui-ci : deux studios sur les mêmes projets relanceraient les traitements en cours.",
  failed: "Le studio n'a pas démarré",
  stopped: "Le studio s'est arrêté",
  seeLog: "Le détail est dans le journal :\n{log}",
  noPython: "Python est introuvable :\n{python}\n\nCe prototype utilise le .venv du dépôt (ou STUDIO_PYTHON).",
  noWeb: "L'interface n'est pas construite : lance `pnpm build` dans web/.",
  quitTitle: "Un traitement est en cours",
  quitDetail: "{n} traitement(s) en cours : en quittant maintenant, ils s'arrêtent et repartiront de zéro au prochain lancement.",
  quit: "Quitter", stay: "Annuler", openLog: "Ouvrir le journal",
  lan: "Accès depuis le téléphone (réseau local)",
  lanOn: "Le studio sera joignable depuis le réseau local après redémarrage :\nhttp://{ip}:{port}",
  lanOff: "Le studio ne sera plus joignable que depuis cet ordinateur après redémarrage.",
  restart: "Redémarrer", later: "Plus tard",
  showData: "Afficher le dossier des données", showLog: "Afficher le journal",
} : {
  starting: "Starting the studio…",
  already: "The studio is already running",
  alreadyDetail: "A studio already uses this data folder (in a terminal, or another window):\n{dir}\n\nClose it before opening this one: two studios on the same projects would restart the jobs in progress.",
  failed: "The studio did not start",
  stopped: "The studio stopped",
  seeLog: "Details are in the log:\n{log}",
  noPython: "Python was not found:\n{python}\n\nThis prototype uses the repo's .venv (or STUDIO_PYTHON).",
  noWeb: "The interface is not built: run `pnpm build` in web/.",
  quitTitle: "A job is in progress",
  quitDetail: "{n} job(s) in progress: quitting now stops them, and they start over on the next launch.",
  quit: "Quit", stay: "Cancel", openLog: "Open the log",
  lan: "Access from the phone (local network)",
  lanOn: "The studio will be reachable from the local network after a restart:\nhttp://{ip}:{port}",
  lanOff: "The studio will only be reachable from this computer after a restart.",
  restart: "Restart", later: "Later",
  showData: "Show the data folder", showLog: "Show the log",
};
// STUDIO_DESKTOP_AUTO=1 : aucun dialogue, la réponse `auto` est prise d'office (essais sans clic)
const AUTO = process.env.STUDIO_DESKTOP_AUTO === "1";
function box(options, auto = 0) {
  if (AUTO) {
    logStream.write(`[desktop] dialogue : ${options.message} -> ${options.buttons[auto]}\n`);
    return Promise.resolve({ response: auto });
  }
  return win ? dialog.showMessageBox(win, options) : dialog.showMessageBox(options);
}
const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, key) => values[key]);

let win = null;
let port = PORT;
let stopping = false;
let procs = [];          // { name, child }
let settingsFile, logFile, logStream;

// --- Réglages de l'application (pas ceux du studio) --------------------------------------------

function settings() {
  try {
    return JSON.parse(fs.readFileSync(settingsFile, "utf8"));
  } catch {
    return {};
  }
}

function saveSettings(values) {
  fs.writeFileSync(settingsFile, JSON.stringify({ ...settings(), ...values }, null, 2));
}

function lanIp() {
  for (const addresses of Object.values(os.networkInterfaces())) {
    for (const a of addresses || []) {
      if (a.family === "IPv4" && !a.internal) return a.address;
    }
  }
  return null;
}

// --- Lancement des deux process ----------------------------------------------------------------

function environment() {
  // lancée du Finder, l'application n'hérite pas du PATH du terminal : sans ces dossiers, ni node (npx,
  // codex) ni les outils installés par Homebrew ou dans ~/.local/bin (claude) ne se trouvent
  const extra = WINDOWS ? [] : ["/opt/homebrew/bin", "/usr/local/bin", path.join(os.homedir(), ".local", "bin")];
  const current = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  const merged = [...current, ...extra.filter((dir) => !current.includes(dir))];
  return {
    ...process.env,
    PATH: merged.join(path.delimiter),
    PYTHONPATH: BACKEND,
    PYTHONUTF8: "1",
    PYTHONUNBUFFERED: "1",
    STUDIO_DATA_DIR: DATA_DIR,
    STUDIO_PORT: String(port),
    STUDIO_NO_BROWSER: "1",
  };
}

function launch(name, args) {
  // detached : chef de son propre groupe de process, pour retrouver à l'arrêt tout ce qu'il a lancé
  const child = spawn(PYTHON, ["-m", "studio", ...args], {
    cwd: BACKEND, env: environment(), detached: !WINDOWS, stdio: ["ignore", "pipe", "pipe"], windowsHide: true,
  });
  for (const stream of [child.stdout, child.stderr]) {
    stream.on("data", (chunk) => logStream.write(chunk));
  }
  const entry = { name, child, code: null, exited: false };
  child.on("exit", (code, signal) => {
    entry.exited = true;
    entry.code = code;
    logStream.write(`[desktop] ${name} : arrêté (code ${code}, signal ${signal})\n`);
    if (!stopping) onDeath(entry);
  });
  child.on("error", (error) => {
    entry.exited = true;
    logStream.write(`[desktop] ${name} : ${error.message}\n`);
    if (!stopping) onDeath(entry);
  });
  procs.push(entry);
  return entry;
}

async function onDeath(entry) {
  if (stopping) return;
  if (entry.name === "worker" && entry.code === BUSY_EXIT) {
    await fatal(T.already, fill(T.alreadyDetail, { dir: DATA_DIR }), false);
  } else {
    await fatal(win && ready ? T.stopped : T.failed, fill(T.seeLog, { log: logFile }), true);
  }
}

let ready = false;
let failing = false;

async function fatal(message, detail, withLog) {
  if (failing) return;
  failing = true;
  const buttons = withLog ? [T.quit, T.openLog] : [T.quit];
  const { response } = await box({ type: "error", message, detail, buttons, defaultId: 0 });
  if (withLog && response === 1) shell.showItemInFolder(logFile);
  await quit();
}

function answers(candidate) {
  return new Promise((resolve) => {
    const socket = net.connect({ port: candidate, host: "127.0.0.1" });
    socket.setTimeout(500);
    socket.once("connect", () => { socket.destroy(); resolve(true); });
    socket.once("timeout", () => { socket.destroy(); resolve(false); });
    socket.once("error", () => resolve(false));
  });
}

async function portFree(candidate, host) {
  // quelqu'un écoute déjà ? Sur Mac, se lier à 127.0.0.1 réussit même quand un autre serveur tient le
  // port sur toutes les interfaces (le studio du terminal écoute sur 0.0.0.0) : on essaie donc de s'y connecter
  if (await answers(candidate)) return false;
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once("error", () => resolve(false));
    server.once("listening", () => server.close(() => resolve(true)));
    server.listen(candidate, host);
  });
}

function freePort(host) {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, host, () => {
      const found = server.address().port;
      server.close(() => resolve(found));
    });
  });
}

async function status() {
  const response = await fetch(`http://127.0.0.1:${port}/api/status`, { signal: AbortSignal.timeout(2000) });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function waitReady(worker) {
  const deadline = Date.now() + START_TIMEOUT;
  while (Date.now() < deadline && !failing && !stopping) {
    try {
      const state = await status();
      // le battement de cœur doit être celui de notre worker, pas celui d'un autre studio
      if (state.worker.alive && state.worker.pid === worker.child.pid) return true;
    } catch {
      // l'API n'écoute pas encore
    }
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  return false;
}

// --- Arrêt : on demande, on attend, puis on force (descendants compris) ----------------------------

function processTable() {
  return new Promise((resolve) => {
    execFile("ps", ["-axo", "pid=,ppid=,pgid=,stat="], { maxBuffer: 8 * 1024 * 1024 }, (error, stdout) => {
      const table = new Map();
      for (const line of (stdout || "").split("\n")) {
        const [pid, ppid, pgid, stat] = line.trim().split(/\s+/);
        if (stat && !stat.startsWith("Z")) table.set(Number(pid), { parent: Number(ppid), group: Number(pgid) });
      }
      resolve(table);
    });
  });
}

// la filiation retrouve un enfant parti dans son propre groupe (le Chrome de HyperFrames) ; le groupe
// retrouve les enfants d'un process déjà mort (même logique que core/system.py, descendants)
function family(roots, table) {
  const found = new Set();
  for (const [pid, { group }] of table) {
    if (roots.includes(group) || roots.includes(pid)) found.add(pid);
  }
  let wave = [...roots, ...found];
  while (wave.length) {
    const next = [];
    for (const [pid, { parent }] of table) {
      if (wave.includes(parent) && !found.has(pid)) {
        found.add(pid);
        next.push(pid);
      }
    }
    wave = next;
  }
  return found;
}

function signalAll(pids, signal) {
  for (const pid of pids) {
    try {
      process.kill(pid, signal);
    } catch {
      // déjà parti
    }
  }
}

async function stopAll() {
  const roots = procs.map((entry) => entry.child.pid).filter(Boolean);
  if (!roots.length) return;
  if (WINDOWS) {
    for (const pid of roots) {
      try {
        execFileSync("taskkill", ["/T", "/F", "/PID", String(pid)], { stdio: "ignore" });
      } catch {
        // déjà parti
      }
    }
    return;
  }
  const seen = family(roots, await processTable());
  signalAll(seen, "SIGTERM");
  const deadline = Date.now() + STOP_GRACE;
  for (;;) {
    const table = await processTable();
    for (const pid of family([...roots, ...seen], table)) seen.add(pid);
    const left = [...seen].filter((pid) => table.has(pid));
    if (!left.length) return;
    if (Date.now() >= deadline) {
      logStream.write(`[desktop] arrêt forcé de ${left.length} process\n`);
      signalAll(left, "SIGKILL");
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
}

async function quit() {
  if (stopping) return;
  stopping = true;
  try {
    await stopAll();
  } finally {
    app.exit(0);
  }
}

// --- Fenêtre -------------------------------------------------------------------------------

const WEB_PREFERENCES = { contextIsolation: true, sandbox: true, nodeIntegration: false, webSecurity: true };

function origin() {
  return `http://127.0.0.1:${port}`;
}

function isOurs(url) {
  try {
    return new URL(url).origin === origin();
  } catch {
    return false;
  }
}

function openOutside(url) {
  // seuls les liens web sortent vers le navigateur par défaut : pas de file:, ni de schéma d'application
  if (/^https?:\/\//i.test(url) || /^mailto:/i.test(url)) shell.openExternal(url);
}

function guard(contents) {
  // une page du studio ouverte dans un onglet (le prompteur) devient une fenêtre ; tout le reste part
  // dans le navigateur
  contents.setWindowOpenHandler(({ url }) => {
    if (isOurs(url)) {
      return { action: "allow", overrideBrowserWindowOptions: { width: 1280, height: 800, webPreferences: WEB_PREFERENCES } };
    }
    openOutside(url);
    return { action: "deny" };
  });
  contents.on("will-navigate", (event, url) => {
    if (!isOurs(url)) {
      event.preventDefault();
      openOutside(url);
    }
  });
}

function splash() {
  const html = `<body style="margin:0;height:100vh;display:grid;place-items:center;background:#111;color:#bbb;`
    + `font:15px -apple-system,Segoe UI,sans-serif">${T.starting}</body>`;
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

function createWindow() {
  win = new BrowserWindow({
    width: 1440, height: 900, minWidth: 900, minHeight: 600, backgroundColor: "#111111",
    webPreferences: WEB_PREFERENCES,
  });
  win.loadURL(splash());
  win.on("closed", () => {
    win = null;
  });
}

function buildMenu() {
  const template = [
    ...(process.platform === "darwin" ? [{ role: "appMenu" }] : []),
    { role: "fileMenu" },
    { role: "editMenu" },
    { role: "viewMenu" },
    {
      label: "Studio",
      submenu: [
        { label: T.lan, type: "checkbox", checked: Boolean(settings().lan), click: toggleLan },
        { type: "separator" },
        { label: T.showData, click: () => shell.openPath(DATA_DIR) },
        { label: T.showLog, click: () => shell.showItemInFolder(logFile) },
      ],
    },
    { role: "windowMenu" },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

async function toggleLan(item) {
  saveSettings({ lan: item.checked });
  const detail = item.checked ? fill(T.lanOn, { ip: lanIp() || "<ip>", port }) : T.lanOff;
  const { response } = await box({
    type: "info", message: T.lan, detail, buttons: [T.restart, T.later], defaultId: 0,
  }, 1);
  if (response === 0 && await confirmQuit()) {
    app.relaunch();
    await quit();
  }
}

async function confirmQuit() {
  let running = 0;
  try {
    running = (await status()).running || 0;
  } catch {
    // l'API ne répond plus : rien à demander
  }
  if (!running) return true;
  const { response } = await box({
    type: "warning", message: T.quitTitle, detail: fill(T.quitDetail, { n: running }),
    buttons: [T.stay, T.quit], defaultId: 0, cancelId: 0,
  }, 1);
  return response === 1;
}

// --- Démarrage -----------------------------------------------------------------------------

async function start() {
  settingsFile = path.join(app.getPath("userData"), "settings.json");
  logFile = path.join(app.getPath("logs"), "studio.log");
  fs.mkdirSync(path.dirname(logFile), { recursive: true });
  logStream = fs.createWriteStream(logFile, { flags: "w" });

  // la page n'a droit à rien de plus qu'un site : ni caméra, ni notifications, ni géolocalisation
  session.defaultSession.setPermissionRequestHandler((contents, permission, callback) => {
    callback(isOurs(contents.getURL()) && ["clipboard-sanitized-write", "clipboard-read", "fullscreen"].includes(permission));
  });
  app.on("web-contents-created", (_, contents) => guard(contents));

  buildMenu();
  createWindow();

  if (!fs.existsSync(PYTHON)) return fatal(T.failed, fill(T.noPython, { python: PYTHON }), false);
  if (!fs.existsSync(path.join(ROOT, "web", "dist", "index.html"))) return fatal(T.failed, T.noWeb, false);

  // 127.0.0.1 par défaut ; le réseau local (prompteur sur le téléphone) seulement si on l'a demandé
  const host = settings().lan ? "0.0.0.0" : "127.0.0.1";
  // le port habituel, pour que l'adresse du téléphone ne change pas ; un autre s'il est pris par un
  // autre logiciel (pris par un studio sur les mêmes données, c'est le worker qui refusera)
  if (!await portFree(port, host)) port = await freePort(host);
  logStream.write(`[desktop] python ${PYTHON}\n[desktop] données ${DATA_DIR}\n[desktop] http://${host}:${port}\n`);

  // le worker d'abord : c'est lui qui prend le verrou du dossier de données
  const worker = launch("worker", ["worker"]);
  launch("api", ["api", "--port", String(port), "--host", host]);

  if (await waitReady(worker)) {
    ready = true;
    if (win) win.loadURL(origin());
  } else if (!failing && !stopping) {
    await fatal(T.failed, fill(T.seeLog, { log: logFile }), true);
  }
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });
  let asking = false;
  app.on("before-quit", async (event) => {
    if (stopping) return;
    event.preventDefault();
    if (asking) return;
    asking = true;
    const leave = await confirmQuit();
    asking = false;
    if (leave) {
      quit();
    } else if (!win) {
      // on a fermé la fenêtre puis renoncé à quitter : on la rouvre
      createWindow();
      win.loadURL(origin());
    }
  });
  // une seule fenêtre principale : la fermer, c'est quitter (sur Mac aussi)
  app.on("window-all-closed", () => app.quit());
  app.whenReady().then(start);
}
