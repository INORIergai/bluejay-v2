export type DesktopTask = {
  id: string;
  base: string;
  title: string;
  root: string;
  dir: string;
  ref: string;
  target: string;
  state: string;
  patch: string;
  log: string;
  tip?: string;
  clean?: boolean;
};
export type Action = 'status' | 'history' | 'check' | 'review' | 'redo' | 'merge' | 'open';
export interface RuntimeAdapter {
  captureScreen(): Promise<string | undefined>;
  openNote(text: string): Promise<string | undefined>;
  selectBackup?(id: string): Promise<string | undefined>;
  selectFolder(): Promise<Folder | undefined>;
  clearFolder(id: string): Promise<void>;
  attachFile(id: string): Promise<{ name: string; bytes: Uint8Array<ArrayBuffer> } | undefined>;
  saveReply(id: string, text: string): Promise<string | undefined>;
  folderTask(id: string, title: string): Promise<DesktopTask | undefined>;
  cancelFolder?(id: string): Promise<void>;
  runFolder(
    id: string,
    request: { prompt: string; agent: string; model?: string; ordinary?: boolean },
  ): Promise<{ sid: string; file: string; reason?: string; reply: string }>;
  readSession(): string | null;
  saveSession(value: string | null): boolean;
  list(): Promise<DesktopTask[]>;
  restore(snapshot: Snapshot): Promise<DesktopTask | undefined>;
  create(title: string): Promise<DesktopTask | undefined>;
  action(id: string, op: Action): Promise<DesktopTask>;
}
declare global {
  interface Window {
    agentAPI?: RuntimeAdapter;
  }
}
export const desktop = typeof window === 'undefined' ? undefined : window.agentAPI;
export type Folder = { id: string; root: string; read?: 'off'|'ask'|'session'; mode?: 'readonly'|'output'|'direct'; backup?: string };
export type Snapshot = Pick<
  DesktopTask,
  'id' | 'title' | 'state' | 'target' | 'tip' | 'patch' | 'clean'
> & { base: string; updated?: string };
const folders = new Map<string, Folder>();
export const currentFolder = (key: string) => folders.get(key);
export function setFolder(key: string, value?: Folder) {
  if (value) folders.set(key, value);
  else folders.delete(key);
  window.dispatchEvent(new Event('bluejay-folder'));
}
export function promoteFolder(from: string, to: string) {
  const grant = folders.get(from);
  if (grant) {
    folders.delete(from);
    setFolder(to, grant);
  }
}
export function resetFolders() {
  folders.clear();
}
