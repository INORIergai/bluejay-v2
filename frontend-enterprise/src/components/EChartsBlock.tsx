import { useEffect, useRef, useState } from 'react';

type EChartsInstance = {
  setOption: (option: unknown, notMerge?: boolean) => void;
  resize: () => void;
  dispose: () => void;
};

type EChartsGlobal = {
  init: (element: HTMLElement, theme?: string, opts?: { renderer?: 'canvas' | 'svg' }) => EChartsInstance;
};

let loader: Promise<void> | null = null;

function loadECharts(): Promise<void> {
  if ((window as unknown as { echarts?: EChartsGlobal }).echarts) return Promise.resolve();
  if (!loader) {
    loader = new Promise<void>((resolve, reject) => {
      const script = document.createElement('script');
      script.src = `${import.meta.env.BASE_URL || '/'}assets/echarts.min.js`;
      script.async = true;
      script.onload = () => resolve();
      script.onerror = () => {
        loader = null;
        reject(new Error('ECharts load failed'));
      };
      document.head.appendChild(script);
    });
  }
  return loader;
}

export default function EChartsBlock({ option }: { option: unknown }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let disposed = false;
    let chart: EChartsInstance | undefined;
    let observer: ResizeObserver | undefined;
    loadECharts()
      .then(() => {
        if (disposed || !containerRef.current) return;
        const echarts = (window as unknown as { echarts?: EChartsGlobal }).echarts;
        if (!echarts) throw new Error('ECharts missing');
        chart = echarts.init(containerRef.current, undefined, { renderer: 'canvas' });
        chart.setOption(option, true);
        observer = new ResizeObserver(() => chart?.resize());
        observer.observe(containerRef.current);
      })
      .catch(() => {
        if (!disposed) setError('图表渲染失败');
      });
    return () => {
      disposed = true;
      observer?.disconnect();
      chart?.dispose();
    };
  }, [option]);

  if (error) return <p className="text-sm text-red-600">{error}</p>;
  return <div ref={containerRef} className="md-echarts" style={{ width: '100%', height: 360 }} />;
}
