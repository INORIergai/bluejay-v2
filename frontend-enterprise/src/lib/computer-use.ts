import { api } from '@/api/client';

export const COMPUTER_USE_TOOL_ROUTE = '/enterprise/platform/tools/computer-use';

export const COMPUTER_USE_CATALOG_ENTRY = {
  id: 'builtin:computer-use',
  title: 'Bluejay 电脑操作',
  description: '截取窗口、分析画面、处理本机文本。',
  meta: '内置桌面工具',
  tags: ['操作电脑', '本机桌面'],
};

export type ComputerUseSetupIssue =
  | 'local_only'
  | 'not_installed'
  | 'installation_incomplete'
  | 'unsupported_platform'
  | 'macos_version'
  | 'x11_required';

export type ComputerUseStatus = {
  available: boolean;
  reason?: ComputerUseSetupIssue | null;
  platform?: 'darwin' | 'win32' | 'linux';
  helper_directory?: string;
};

export const MAC_COMPUTER_USE_PERMISSIONS = [
  ['accessibility', '辅助功能'],
  ['screen_recording', '录屏与系统录音'],
] as const;

export type MacComputerUsePermissions = Record<(typeof MAC_COMPUTER_USE_PERMISSIONS)[number][0], boolean>;

export type ComputerUsePermissionCheck =
  | { state: 'helper_unavailable' | 'helper_timeout' | 'desktop_unavailable' }
  | {
    state: 'ready' | 'permissions_required';
    permissions: MacComputerUsePermissions;
    helper_directory?: string;
  };

export function getComputerUseStatus(
  { includeHelperDirectory = false }: { includeHelperDirectory?: boolean } = {},
) {
  return api.get<ComputerUseStatus>(
    includeHelperDirectory
      ? '/api/chat/computer-use?include_helper_directory=true'
      : '/api/chat/computer-use',
  );
}

export function checkComputerUsePermissions() {
  return api.post<ComputerUsePermissionCheck>('/api/chat/computer-use/check', {});
}
