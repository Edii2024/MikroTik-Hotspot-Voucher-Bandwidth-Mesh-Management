// Electron shell for SuuLink Voucher Wifi.
// Starts the FastAPI backend as a child process, waits for /health, then shows the admin panel.
const { app, BrowserWindow, Menu, shell, dialog, clipboard } = require('electron');
const os = require('os');
const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const net = require('net');
const path = require('path');

const REPO_ROOT = path.resolve(__dirname, '..');
const isPackaged = app.isPackaged;

let backend = null;
let backendLog = '';
let mainWindow = null;
let quitting = false;
let cfg = null;

// ---------- settings (userData/desktop-config.json) ----------
function dataDir() {
  return app.getPath('userData');
}

function backupsDir() {
  const d = isPackaged ? path.join(dataDir(), 'backups') : path.join(REPO_ROOT, 'data', 'backups');
  fs.mkdirSync(d, { recursive: true });
  return d;
}

function configPath() {
  return path.join(dataDir(), 'desktop-config.json');
}

function loadConfig() {
  const defaults = {
    // 0.0.0.0 so MikroTik routers on the LAN can reach the portal API (/api/v1/public, /capport).
    // Set to 127.0.0.1 if routers never need to call this machine.
    host: '0.0.0.0',
    // Not 8000: Laravel (artisan serve), Django and many dev servers default to it.
    port: 8780,
    routerDriver: 'live',
    enforcerInterval: 60,
  };
  let saved = {};
  if (!fs.existsSync(configPath())) {
    fs.mkdirSync(dataDir(), { recursive: true });
    fs.writeFileSync(configPath(), JSON.stringify(defaults, null, 2));
  } else {
    try {
      // Strip a UTF-8 BOM (Notepad / PowerShell add one) before parsing.
      saved = JSON.parse(fs.readFileSync(configPath(), 'utf8').replace(/^﻿/, ''));
    } catch (err) {
      // Never overwrite a file the user edited; fall back to defaults for this run only.
      console.error(`Invalid ${configPath()}: ${err.message} - using defaults`);
    }
  }
  return { ...defaults, ...saved };
}

// The secret key signs logins and encrypts stored router passwords, so it must stay the same forever.
function secretKey() {
  const file = path.join(dataDir(), 'secret.key');
  try {
    const k = fs.readFileSync(file, 'utf8').trim();
    if (k.length >= 32) return k;
  } catch { /* create below */ }
  const k = crypto.randomBytes(48).toString('base64url');
  fs.writeFileSync(file, k, { mode: 0o600 });
  return k;
}

// ---------- backend process ----------
function backendCommand() {
  if (isPackaged) {
    const exe = path.join(process.resourcesPath, 'backend', 'meshvoucher-backend.exe');
    return { cmd: exe, args: [], cwd: path.dirname(exe) };
  }
  const py = path.join(REPO_ROOT, '.venv', 'Scripts', 'python.exe');
  return { cmd: fs.existsSync(py) ? py : 'python', args: [path.join(__dirname, 'backend_entry.py')], cwd: REPO_ROOT };
}

function backendEnv() {
  const env = { ...process.env, MV_HOST: cfg.host, MV_PORT: String(cfg.port), PYTHONUNBUFFERED: '1' };
  env.MV_ROUTER_DRIVER = env.MV_ROUTER_DRIVER || cfg.routerDriver;
  env.MV_ENFORCER_INTERVAL = env.MV_ENFORCER_INTERVAL || String(cfg.enforcerInterval);
  if (isPackaged) {
    // Installed app: everything lives in %APPDATA%\SuuLink Voucher Wifi
    const dbFile = path.join(dataDir(), 'meshvoucher.db').replace(/\\/g, '/');
    env.MV_DATABASE_URL = env.MV_DATABASE_URL || `sqlite:///${dbFile}`;
    env.MV_UPLOAD_DIR = env.MV_UPLOAD_DIR || path.join(dataDir(), 'uploads');
    env.MV_BACKUP_DIR = env.MV_BACKUP_DIR || path.join(dataDir(), 'backups');
    env.MV_SECRET_KEY = env.MV_SECRET_KEY || secretKey();
    fs.mkdirSync(env.MV_UPLOAD_DIR, { recursive: true });
  }
  // In development the repo's own meshvoucher.db, data/uploads and secret key defaults are used,
  // so routers already added from the web version keep working.
  return env;
}

// Windows lets one process bind 127.0.0.1:port while another binds 0.0.0.0:port, and requests then
// hit either server at random, so check the wildcard, loopback and configured addresses.
async function portFree(port, host) {
  for (const h of new Set([host, '0.0.0.0', '127.0.0.1'])) {
    if (!(await bindable(port, h))) return false;
  }
  return true;
}

function bindable(port, host) {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.once('error', () => resolve(false));
    srv.once('listening', () => srv.close(() => resolve(true)));
    srv.listen({ port, host, exclusive: true });
  });
}

function startBackend() {
  const { cmd, args, cwd } = backendCommand();
  const logFile = path.join(dataDir(), 'backend.log');
  const logStream = fs.createWriteStream(logFile, { flags: 'w' });
  backend = spawn(cmd, args, { cwd, env: backendEnv(), windowsHide: true });
  const onData = (chunk) => {
    logStream.write(chunk);
    backendLog = (backendLog + chunk.toString()).slice(-8000);
  };
  backend.stdout.on('data', onData);
  backend.stderr.on('data', onData);
  backend.on('error', (err) => onData(Buffer.from(`\nFailed to launch ${cmd}: ${err.message}\n`)));
  backend.on('exit', (code) => {
    logStream.end();
    backend = null;
    if (!quitting) showBackendError(`Server stopped (exit code ${code}).\n\n${backendLog}`);
  });
}

function stopBackend() {
  if (backend) {
    backend.kill();
    backend = null;
  }
}

function waitForHealth(timeoutMs = 60000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const tick = () => {
      if (!backend) return reject(new Error('Server process exited'));
      const req = http.get({ host: '127.0.0.1', port: cfg.port, path: '/health', timeout: 2000 }, (res) => {
        res.resume();
        if (res.statusCode === 200) return resolve();
        retry();
      });
      req.on('error', retry);
      req.on('timeout', () => { req.destroy(); });
    };
    const retry = () => {
      if (Date.now() - started > timeoutMs) return reject(new Error('Timed out waiting for the server'));
      setTimeout(tick, 400);
    };
    tick();
  });
}

function showBackendError(text) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (!mainWindow.webContents.getURL().startsWith('file:')) {
      mainWindow.loadFile(path.join(__dirname, 'splash.html')).then(() =>
        mainWindow.webContents.send('backend-error', text));
    } else {
      mainWindow.webContents.send('backend-error', text);
    }
  }
}

// ---------- window & menu ----------
function baseUrl() {
  return `http://127.0.0.1:${cfg.port}`;
}

// IPv4 addresses phones on the same network can use to reach this PC.
function lanAddresses() {
  return Object.values(os.networkInterfaces()).flat()
    .filter((i) => i && i.family === 'IPv4' && !i.internal).map((i) => i.address);
}

async function showPhoneLinks() {
  const ips = cfg.host === '127.0.0.1' ? [] : lanAddresses();
  const urls = ips.map((ip) => `http://${ip}:${cfg.port}/m/`);
  const detail = urls.length
    ? `Open one of these on a phone connected to the same network:\n\n${urls.join('\n')}\n\n` +
      'Allow the app through Windows Firewall if the phone cannot connect. ' +
      'On the phone, use "Add to Home Screen" to install it.'
    : (cfg.host === '127.0.0.1'
      ? `The server only accepts connections from this PC ("host": "127.0.0.1" in ${configPath()}).`
      : 'No network connection found.');
  const buttons = urls.length ? ['Copy link', 'Open here', 'Close'] : ['Open here', 'Close'];
  const { response } = await dialog.showMessageBox(mainWindow, {
    type: 'info', title: 'Mobile app', message: 'SuuLink mobile app', detail, buttons,
  });
  const choice = buttons[response];
  if (choice === 'Copy link') clipboard.writeText(urls[0]);
  if (choice === 'Open here') shell.openExternal(`${baseUrl()}/m/`);
}

function buildMenu() {
  const template = [
    {
      label: 'File',
      submenu: [
        { label: 'Open in Browser', click: () => shell.openExternal(`${baseUrl()}/admin/dashboard`) },
        { label: 'Backup && Restore…', accelerator: 'CmdOrCtrl+B',
          click: () => mainWindow.loadURL(`${baseUrl()}/admin/settings#backup`) },
        { label: 'Open Backups Folder', click: () => shell.openPath(backupsDir()) },
        { label: 'Open Data Folder', click: () => shell.openPath(dataDir()) },
        { type: 'separator' },
        { label: 'Edit Desktop Settings…', click: () => shell.openPath(configPath()) },
        { label: 'Restart Server', click: restartBackend },
        { type: 'separator' },
        { role: 'quit' },
      ],
    },
    {
      label: 'View',
      submenu: [
        { label: 'Dashboard', accelerator: 'CmdOrCtrl+H', click: () => mainWindow.loadURL(`${baseUrl()}/admin/dashboard`) },
        { label: 'Mobile App / Open on Phone…', accelerator: 'CmdOrCtrl+M', click: showPhoneLinks },
        { type: 'separator' },
        { role: 'reload' }, { role: 'forceReload' }, { type: 'separator' },
        { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' },
        { role: 'togglefullscreen' }, { role: 'toggleDevTools' },
      ],
    },
    { role: 'editMenu' },
    {
      label: 'Help',
      submenu: [
        { label: 'Set Up a Router', click: () => mainWindow.loadURL(`${baseUrl()}/admin/setup`) },
        { label: 'User Guide', click: () => mainWindow.loadURL(`${baseUrl()}/admin/guide`) },
        { label: 'API Docs', click: () => shell.openExternal(`${baseUrl()}/docs`) },
        { label: 'Server Log', click: () => shell.openPath(path.join(dataDir(), 'backend.log')) },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 880,
    minWidth: 900,
    minHeight: 600,
    title: 'SuuLink Voucher Wifi',
    icon: path.join(__dirname, 'assets', process.platform === 'win32' ? 'icon.ico' : 'icon.png'),
    backgroundColor: '#0b1220',
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  mainWindow.once('ready-to-show', () => mainWindow.show());
  mainWindow.on('page-title-updated', (e) => e.preventDefault()); // keep "— port N" visible

  // Keep the app on our own server; anything else opens in the default browser.
  const isOwn = (url) => url.startsWith(baseUrl()) || url.startsWith('file:');
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    // Ticket printing opens a same-origin window; allow it so window.print() works.
    if (url.startsWith(baseUrl())) return { action: 'allow' };
    shell.openExternal(url);
    return { action: 'deny' };
  });
  mainWindow.webContents.on('will-navigate', (e, url) => {
    if (!isOwn(url)) { e.preventDefault(); shell.openExternal(url); }
  });
  mainWindow.on('closed', () => { mainWindow = null; });
  return mainWindow.loadFile(path.join(__dirname, 'splash.html'));
}

async function bootBackend() {
  // If another app (Laravel, XAMPP, ...) holds the port, move to the next free one instead of failing.
  const wanted = cfg.port;
  let port = wanted;
  while (!(await portFree(port, cfg.host))) {
    port += 1;
    if (port > wanted + 100) {
      showBackendError(`No free port found between ${wanted} and ${wanted + 100}.\n\n` +
        `Change "port" in:\n${configPath()}\nthen choose File → Restart Server.`);
      return;
    }
  }
  cfg.port = port;
  if (port !== wanted) console.warn(`Port ${wanted} is busy, using ${port} instead`);
  if (mainWindow) mainWindow.setTitle(`SuuLink Voucher Wifi — port ${port}`);
  startBackend();
  try {
    await waitForHealth();
    if (mainWindow) mainWindow.loadURL(`${baseUrl()}/admin/dashboard`);
  } catch (err) {
    showBackendError(`${err.message}\n\n${backendLog}`);
  }
}

async function restartBackend() {
  quitting = true; // suppress the "server stopped" error while we restart on purpose
  if (backend) {
    const proc = backend;
    await new Promise((r) => { proc.once('exit', r); stopBackend(); });
  }
  quitting = false;
  cfg = loadConfig();
  if (mainWindow) await mainWindow.loadFile(path.join(__dirname, 'splash.html'));
  await bootBackend();
}

// ---------- lifecycle ----------
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) { if (mainWindow.isMinimized()) mainWindow.restore(); mainWindow.focus(); }
  });

  app.whenReady().then(async () => {
    cfg = loadConfig();
    buildMenu();
    await createWindow();
    await bootBackend();
  });

  app.on('window-all-closed', () => app.quit());
  app.on('before-quit', () => { quitting = true; stopBackend(); });
  process.on('exit', stopBackend);
}
