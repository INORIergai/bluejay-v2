import {useEffect, useState} from 'react';
import {getDocument, GlobalWorkerOptions, type PDFDocumentProxy, type RenderTask} from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';

GlobalWorkerOptions.workerSrc = workerUrl;

// Render pixels only. No PDF actions, embedded frames, annotations or remote assets.
export default function PdfPreview({file}:{file:Blob}) {
  const [pdf, setPdf] = useState<PDFDocumentProxy>();
  const [page, setPage] = useState(1);
  const [error, setError] = useState(false);
  const [canvas, setCanvas] = useState<HTMLCanvasElement|null>(null);

  useEffect(() => {
    let stopped = false;
    let task:ReturnType<typeof getDocument>|undefined;
    async function open() {
      const data = await file.arrayBuffer();
      if (stopped) return;
      task = getDocument({data, useWorkerFetch:false, useWasm:false, maxImageSize:16000000,
                          disableAutoFetch:true, enableXfa:false});
      task.onPassword = () => {
        if (!stopped) setError(true);
        void task?.destroy();
      };
      const doc = await task.promise;
      if (!stopped) setPdf(doc);
    }
    open().catch(() => { if (!stopped) setError(true); });
    return () => { stopped = true; void task?.destroy(); };
  }, [file]);

  useEffect(() => {
    if (!pdf || !canvas) return;
    let stopped = false;
    let task:RenderTask|undefined;
    async function draw(doc:PDFDocumentProxy, target:HTMLCanvasElement) {
      const current = await doc.getPage(page);
      if (stopped) return;
      const size = current.getViewport({scale:1});
      const scale = Math.min(1500/size.width, 3000/size.height);
      if (!Number.isFinite(scale) || scale<=0) throw Error();
      const viewport = current.getViewport({scale});
      target.width = Math.ceil(viewport.width);
      target.height = Math.ceil(viewport.height);
      task = current.render({canvas:target, viewport, annotationMode:0});
      await task.promise;
      current.cleanup();
    }
    draw(pdf,canvas).catch(() => { if (!stopped) setError(true); });
    return () => { stopped = true; task?.cancel(); };
  }, [pdf,canvas,page]);

  if (error) return <p role="status">无法预览此文件，请下载原件。</p>;
  if (!pdf) return <p role="status">加载中…</p>;
  return <>
    <div className="sticky top-0 flex items-center justify-between bg-white py-2">
      <button disabled={page===1} onClick={()=>setPage(page-1)}>上一页</button>
      <span>{page} / {pdf.numPages}</span>
      <button disabled={page===pdf.numPages} onClick={()=>setPage(page+1)}>下一页</button>
    </div>
    <canvas className="w-full border" ref={setCanvas} aria-label="PDF 预览"/>
  </>;
}
