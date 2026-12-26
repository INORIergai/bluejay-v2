const {contextBridge,ipcRenderer}=require('electron');
if(process.isMainFrame && location.protocol==='file:')
  contextBridge.exposeInMainWorld('agentAPI',Object.freeze({connect:address=>ipcRenderer.invoke('connect',address)}));
