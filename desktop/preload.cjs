const { contextBridge, ipcRenderer } = require('electron');
const origin = process.argv
  .find((a) => a.startsWith('--bluejay-origin='))
  ?.slice('--bluejay-origin='.length);
if (process.isMainFrame && location.origin === origin && !location.pathname.startsWith('/api/')) {
  contextBridge.exposeInMainWorld(
    'agentAPI',
    Object.freeze({
      readSession: () => ipcRenderer.sendSync('session-read'),
      saveSession: (value) => ipcRenderer.sendSync('session-write', value),
      captureScreen: () => ipcRenderer.invoke('screen-once'),
      openNote: (text) => ipcRenderer.invoke('note-create', text),
      list: () => ipcRenderer.invoke('tasks-list'),
      restore: (snapshot) => ipcRenderer.invoke('tasks-restore', snapshot),
      selectBackup: (id) => ipcRenderer.invoke('folder-backup', id),
      selectFolder: () => ipcRenderer.invoke('folder-select'),
      clearFolder: (id) => ipcRenderer.invoke('folder-clear', id),
      attachFile: (id) => ipcRenderer.invoke('folder-attach', id),
      saveReply: (id, text) => ipcRenderer.invoke('folder-save', id, text),
      folderTask: (id, title) => ipcRenderer.invoke('folder-task', id, title),
      cancelFolder: (id) => ipcRenderer.invoke('folder-cancel', id),
      runFolder: (id, request) => ipcRenderer.invoke('folder-run', id, request),
      create: (title) => ipcRenderer.invoke('tasks-create', title),
      action: (id, op) => ipcRenderer.invoke('tasks-action', id, op),
    }),
  );
}
