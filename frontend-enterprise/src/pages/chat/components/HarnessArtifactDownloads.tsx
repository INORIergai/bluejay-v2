import { useEffect, useState } from 'react';

import StaffdeckIcon from '@/components/StaffdeckIcon';
import { notify } from '@/components/ui/app-toast';
import { api } from '@/api/client';
import type { HarnessWorkspaceArtifact } from '@/types';

import {
  CHAT_ARTIFACTS_CLASS,
  CHAT_ARTIFACT_BUTTON_CLASS,
  CHAT_ARTIFACT_COPY_CLASS,
  CHAT_ARTIFACT_HEADING_CLASS,
  CHAT_ARTIFACT_ICON_CLASS,
  CHAT_ARTIFACT_IMAGE_CARD_CLASS,
  CHAT_ARTIFACT_IMAGE_CLASS,
  CHAT_ARTIFACT_IMAGE_DOWNLOAD_CLASS,
  CHAT_ARTIFACT_IMAGE_FOOTER_CLASS,
  CHAT_ARTIFACT_IMAGE_LINK_CLASS,
  CHAT_ARTIFACT_IMAGE_PLACEHOLDER_CLASS,
  CHAT_ARTIFACT_LIST_CLASS,
  CHAT_ARTIFACT_META_CLASS,
  CHAT_ARTIFACT_NAME_CLASS,
} from '../chatPageStyles';

type HarnessArtifactDownloadsProps = {
  artifacts: HarnessWorkspaceArtifact[];
  tenantId: string;
  sessionId: string;
};

export default function HarnessArtifactDownloads({
  artifacts,
  tenantId,
  sessionId,
}: HarnessArtifactDownloadsProps) {
  const [downloading, setDownloading] = useState('');

  const [driveFile, setDriveFile] = useState<HarnessWorkspaceArtifact | null>(null);
  const [target, setTarget] = useState('');
  const [sending, setSending] = useState(false);
  useEffect(() => { setDriveFile(null); }, [sessionId]);

  async function prepareDrive(mkdir: boolean) {
    if (!driveFile || !target.trim() || sending) return;
    setSending(true);
    try {
      await api.post('/api/bluejay/drive/' + encodeURIComponent(sessionId), {
        operation: mkdir ? 'mkdir' : 'artifact',
        target: 'M:/_agent_output/' + target.trim(),
        ...(mkdir ? {} : { task_frame_id: driveFile.task_frame_id, path: driveFile.path }),
      });
      setDriveFile(null);
      window.dispatchEvent(new Event('bluejay-drive-review'));
    } catch (error) {
      notify.error(error instanceof Error ? error.message : '请检查个人 M 盘授权及目标路径');
    } finally {
      setSending(false);
    }
  }

  if (artifacts.length === 0) return null;

  async function downloadArtifact(artifact: HarnessWorkspaceArtifact) {
    const identity = `${artifact.task_frame_id}\u001f${artifact.path}`;
    const filename = artifactFilename(artifact.display_name || artifact.path);
    setDownloading(identity);
    try {
      const blob = await api.blob(artifactApiPath(artifact, tenantId, sessionId));
      const objectUrl = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(objectUrl);
      notify.success(`已下载文件：${filename}`);
    } catch (error) {
      notify.error(error instanceof Error ? error.message : '文件下载失败');
    } finally {
      setDownloading('');
    }
  }

  return (
    <div className={CHAT_ARTIFACTS_CLASS} aria-label="生成文件">
      <div className={CHAT_ARTIFACT_HEADING_CLASS}>
        <StaffdeckIcon name="folder" size={14} />
        <span>生成文件</span>
        {artifacts.map(file=><button key={file.task_frame_id+file.path} type="button" className="max-w-36 truncate text-xs text-blue-600" onClick={()=>window.dispatchEvent(new CustomEvent('bluejay-preview',{detail:{session:sessionId,file}}))}>预览 {artifactFilename(file.path)}</button>)}
      </div>
      <div className="flex flex-wrap gap-3">
        {artifacts.filter(file => /\.(docx|xlsx|pptx|pdf|md|txt|json|csv)$/i.test(file.path)).map(file =>
          <button key={file.task_frame_id + ':' + file.path} type="button" className="max-w-full truncate text-xs text-blue-700"
            onClick={() => { setDriveFile(file); setTarget(artifactFilename(file.path)); }}>
            保存到 M 盘 · {artifactFilename(file.path)}
          </button>)}
      </div>
      {driveFile && <div className="space-y-2 rounded-lg border bg-white p-3 text-xs text-slate-700">
        <p className="break-all">来源文件 {driveFile.path}</p>
        <label className="flex flex-wrap items-center gap-1">M:/_agent_output/
          <input className="min-w-0 flex-1 rounded border p-2" value={target} aria-label="个人输出目录下的文件或目录名"
            onChange={e => setTarget(e.target.value)} />
        </label>
        <p>文件名可包含已有子目录。新建目录时只填写目录名。确认后仅执行一次，不覆盖同名文件。</p>
        <div className="flex gap-4">
          <button type="button" disabled={sending} className="text-blue-700" onClick={() => prepareDrive(false)}>核对并保存</button>
          <button type="button" disabled={sending} onClick={() => prepareDrive(true)}>新建目录</button>
          <button type="button" onClick={() => setDriveFile(null)}>取消</button>
        </div>
      </div>}
      <div className={CHAT_ARTIFACT_LIST_CLASS}>
        {artifacts.map((artifact) => {
          const identity = `${artifact.task_frame_id}\u001f${artifact.path}`;
          const filename = artifactFilename(artifact.display_name || artifact.path);
          const isDownloading = downloading === identity;
          if (isImageArtifact(artifact)) {
            return (
              <ArtifactImagePreview
                artifact={artifact}
                identity={identity}
                filename={filename}
                isDownloading={isDownloading}
                key={identity}
                tenantId={tenantId}
                sessionId={sessionId}
                onDownload={() => void downloadArtifact(artifact)}
              />
            );
          }
          return (
            <button
              type="button"
              className={CHAT_ARTIFACT_BUTTON_CLASS}
              key={identity}
              disabled={isDownloading || !sessionId || !tenantId}
              aria-label={`下载文件 ${filename}`}
              aria-busy={isDownloading}
              onClick={() => void downloadArtifact(artifact)}
            >
              <span className={CHAT_ARTIFACT_ICON_CLASS}>
                <StaffdeckIcon name="file" size={17} />
              </span>
              <span className={CHAT_ARTIFACT_COPY_CLASS}>
                <span className={CHAT_ARTIFACT_NAME_CLASS} data-i18n-ignore>
                  {filename}
                </span>
                <span className={CHAT_ARTIFACT_META_CLASS}>
                  {isDownloading ? '下载中' : artifactMeta(artifact)}
                </span>
              </span>
              <StaffdeckIcon name="download" size={16} />
            </button>
          );
        })}
      </div>
    </div>
  );
}

type ArtifactImagePreviewProps = {
  artifact: HarnessWorkspaceArtifact;
  identity: string;
  filename: string;
  isDownloading: boolean;
  tenantId: string;
  sessionId: string;
  onDownload: () => void;
};

function ArtifactImagePreview({
  artifact,
  identity,
  filename,
  isDownloading,
  tenantId,
  sessionId,
  onDownload,
}: ArtifactImagePreviewProps) {
  const [previewUrl, setPreviewUrl] = useState('');
  const [previewFailed, setPreviewFailed] = useState(false);

  useEffect(() => {
    if (!tenantId || !sessionId) return undefined;
    let disposed = false;
    let objectUrl = '';
    setPreviewUrl('');
    setPreviewFailed(false);

    void api.blob(artifactApiPath(artifact, tenantId, sessionId))
      .then((blob) => {
        if (disposed) return;
        objectUrl = window.URL.createObjectURL(blob);
        setPreviewUrl(objectUrl);
      })
      .catch(() => {
        if (!disposed) setPreviewFailed(true);
      });

    return () => {
      disposed = true;
      if (objectUrl) window.URL.revokeObjectURL(objectUrl);
    };
  }, [artifact.path, artifact.task_frame_id, identity, sessionId, tenantId]);

  return (
    <figure className={CHAT_ARTIFACT_IMAGE_CARD_CLASS}>
      {previewUrl ? (
        <a
          className={CHAT_ARTIFACT_IMAGE_LINK_CLASS}
          href={previewUrl}
          target="_blank"
          rel="noreferrer"
          aria-label={`查看图片 ${filename}`}
        >
          <img
            className={CHAT_ARTIFACT_IMAGE_CLASS}
            src={previewUrl}
            alt={filename}
            loading="lazy"
            decoding="async"
          />
        </a>
      ) : (
        <div className={CHAT_ARTIFACT_IMAGE_PLACEHOLDER_CLASS} aria-live="polite">
          {previewFailed ? '图片预览不可用，可下载查看' : '正在加载图片…'}
        </div>
      )}
      <figcaption className={CHAT_ARTIFACT_IMAGE_FOOTER_CLASS}>
        <span className={CHAT_ARTIFACT_COPY_CLASS}>
          <span className={CHAT_ARTIFACT_NAME_CLASS} data-i18n-ignore>{filename}</span>
          <span className={CHAT_ARTIFACT_META_CLASS}>{artifactMeta(artifact)}</span>
        </span>
        <button
          type="button"
          className={CHAT_ARTIFACT_IMAGE_DOWNLOAD_CLASS}
          disabled={isDownloading || !sessionId || !tenantId}
          aria-label={`下载图片 ${filename}`}
          aria-busy={isDownloading}
          onClick={onDownload}
        >
          <StaffdeckIcon name="download" size={16} />
        </button>
      </figcaption>
    </figure>
  );
}

export function artifactApiPath(
  artifact: HarnessWorkspaceArtifact,
  tenantId: string,
  sessionId: string,
): string {
  const query = new URLSearchParams({
    tenant_id: tenantId,
    path: artifact.path,
  });
  return `/api/chat/sessions/${encodeURIComponent(sessionId)}/artifacts/`
    + `${encodeURIComponent(artifact.task_frame_id)}?${query.toString()}`;
}

function artifactFilename(path: string): string {
  const filename = path.replace(/\\/g, '/').split('/').pop()?.trim() || '';
  return filename.replace(/[\u0000-\u001f\u007f]/g, '').slice(0, 180) || 'artifact';
}

function isImageArtifact(artifact: HarnessWorkspaceArtifact): boolean {
  const contentType = artifact.content_type?.toLowerCase().split(';')[0].trim();
  if (contentType?.startsWith('image/')) return true;
  return /\.(?:apng|avif|bmp|gif|jpe?g|png|svg|webp)$/i.test(
    artifact.display_name || artifact.path,
  );
}

function artifactMeta(artifact: HarnessWorkspaceArtifact): string {
  const size = formatArtifactSize(artifact.size);
  const description = artifact.description?.trim();
  if (description && size) return `${description} · ${size}`;
  if (description) return description;
  return size ? `生成文件 · ${size}` : '生成文件';
}

function formatArtifactSize(size: number | null | undefined): string {
  if (typeof size !== 'number' || !Number.isFinite(size) || size < 0) return '';
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(size < 10 * 1024 ? 1 : 0)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}
