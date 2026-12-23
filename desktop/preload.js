// Only used by the splash screen to show startup errors.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('mvSplash', {
  onError: (cb) => ipcRenderer.on('backend-error', (_e, text) => cb(text)),
});
