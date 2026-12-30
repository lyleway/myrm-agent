/**
 * [INPUT]
 * - pdfjs-dist (POS: 本地单版本 PDF 引擎与随包 worker)
 * - ./PdfPreview.css (POS: 文本层排版样式)
 *
 * [OUTPUT]
 * - PdfPreview: 带页码导航、缩放、Canvas 与可选中文本层的本地离线 PDF 预览器。
 *
 * [POS]
 * PDF 预览不再依赖 react-pdf 与 ungpkg 外链 worker；pdfjs-dist 直接渲染当前页，
 * worker 从同源构建产物加载，文本层由 pdfjs-dist TextLayer 在 Canvas 上叠加。
 */
import React, { memo, useEffect, useRef, useState } from 'react';
import { useTranslations } from 'use-intl';
import * as pdfjsLib from 'pdfjs-dist';
import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist';
import { ChevronLeft, ChevronRight, ZoomIn, ZoomOut } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import { IconPdf } from '@/components/features/icons/PremiumIcons';
import './PdfPreview.css';

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

interface PdfPreviewProps {
  url: string;
  filename: string;
}

const MAX_PAGE_WIDTH = 800;
const SIDE_PADDING = 48;

const PdfPage: React.FC<{ document: PDFDocumentProxy; pageNumber: number; pageWidth: number }> = ({
  document,
  pageNumber,
  pageWidth,
}) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textLayerRef = useRef<HTMLDivElement>(null);
  const [rendered, setRendered] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let renderTask: RenderTask | null = null;
    let textLayer: pdfjsLib.TextLayer | null = null;

    const render = async () => {
      setRendered(false);
      const page = await document.getPage(pageNumber);
      if (cancelled) {
        return;
      }
      const baseViewport = page.getViewport({ scale: 1 });
      const baseScale = pageWidth / baseViewport.width;
      const viewport = page.getViewport({ scale: baseScale });
      const canvas = canvasRef.current;
      const container = textLayerRef.current;
      if (!canvas || !container) {
        return;
      }
      const outputScale = window.devicePixelRatio || 1;
      canvas.width = Math.floor(viewport.width * outputScale);
      canvas.height = Math.floor(viewport.height * outputScale);
      canvas.style.width = `${Math.floor(viewport.width)}px`;
      canvas.style.height = `${Math.floor(viewport.height)}px`;
      container.style.width = `${Math.floor(viewport.width)}px`;
      container.style.height = `${Math.floor(viewport.height)}px`;
      container.style.setProperty('--scale-factor', String(viewport.scale));
      container.style.setProperty('--total-scale-factor', String(viewport.scale));

      renderTask = page.render({
        canvas,
        viewport,
        transform: outputScale === 1 ? undefined : [outputScale, 0, 0, outputScale, 0, 0],
      });
      try {
        await renderTask.promise;
      } catch (error) {
        if (cancelled || (error instanceof Error && error.name === 'RenderingCancelledException')) {
          return;
        }
        throw error;
      }
      if (cancelled) {
        return;
      }
      const textContent = await page.getTextContent();
      if (cancelled) {
        return;
      }
      container.innerHTML = '';
      textLayer = new pdfjsLib.TextLayer({ textContentSource: textContent, container, viewport });
      await textLayer.render();
      if (!cancelled) {
        setRendered(true);
      }
    };

    void render().catch(() => {
      if (!cancelled) {
        setRendered(true);
      }
    });

    return () => {
      cancelled = true;
      renderTask?.cancel();
      textLayer?.cancel();
    };
  }, [document, pageNumber, pageWidth]);

  return (
    <div
      className="relative shadow-lg rounded-lg overflow-hidden bg-white"
      style={{ width: `${Math.floor(pageWidth)}px`, minHeight: '120px' }}
      aria-busy={!rendered}
    >
      <canvas ref={canvasRef} className="block" />
      <div ref={textLayerRef} className="textLayer" />
    </div>
  );
};
PdfPage.displayName = 'PdfPage';

/** PDF 预览组件 */
const PdfPreview: React.FC<PdfPreviewProps> = memo(({ url, filename }) => {
  const t = useTranslations('artifacts');
  const [pdfDocument, setPdfDocument] = useState<PDFDocumentProxy | null>(null);
  const [numPages, setNumPages] = useState<number>(0);
  const [pageNumber, setPageNumber] = useState(1);
  const [scale, setScale] = useState(1.0);
  const [isLoading, setIsLoading] = useState(true);
  const [hasError, setHasError] = useState(false);
  const [containerWidth, setContainerWidth] = useState(648);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }
    const updateWidth = () => {
      setContainerWidth(container.clientWidth || 648);
    };
    updateWidth();
    if (typeof ResizeObserver === 'undefined') {
      return;
    }
    const observer = new ResizeObserver(updateWidth);
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    let cancelled = false;
    setIsLoading(true);
    setHasError(false);
    setPdfDocument(null);
    setNumPages(0);
    setPageNumber(1);

    const loadingTask = pdfjsLib.getDocument({ url });
    loadingTask.promise
      .then((doc) => {
        if (cancelled) {
          void loadingTask.destroy();
          return;
        }
        setPdfDocument(doc);
        setNumPages(doc.numPages);
        setIsLoading(false);
      })
      .catch(() => {
        if (!cancelled) {
          setHasError(true);
          setIsLoading(false);
        }
      });

    return () => {
      cancelled = true;
      void loadingTask.destroy();
    };
  }, [url]);

  const goToPrevPage = () => setPageNumber((prev) => Math.max(prev - 1, 1));
  const goToNextPage = () => setPageNumber((prev) => Math.min(prev + 1, numPages || prev));
  const zoomIn = () => setScale((prev) => Math.min(prev + 0.25, 3));
  const zoomOut = () => setScale((prev) => Math.max(prev - 0.25, 0.5));

  const baseWidth = Math.min(Math.max(containerWidth - SIDE_PADDING, 160), MAX_PAGE_WIDTH);
  const pageWidth = baseWidth * scale;

  if (hasError) {
    return (
      <div className="h-full w-full flex flex-col items-center justify-center gap-4 text-muted-foreground">
        <div className="w-20 h-20 rounded-2xl bg-muted flex items-center justify-center">
          <IconPdf className="w-10 h-10 text-muted-foreground" />
        </div>
        <div className="text-center">
          <p className="font-medium">{t('pdfLoadError')}</p>
          <p className="text-sm mt-1">{filename}</p>
        </div>
      </div>
    );
  }

  return (
    <div ref={containerRef} className="h-full w-full flex flex-col bg-muted/30">
      <div className="flex-shrink-0 flex items-center justify-between px-4 py-2 border-b border-border bg-background/80 backdrop-blur-sm">
        <div className="flex items-center gap-2">
          <Button variant="ghost" size="sm" onClick={goToPrevPage} disabled={pageNumber <= 1} className="h-8 w-8 p-0">
            <ChevronLeft className="w-4 h-4" />
          </Button>
          <span className="text-sm text-muted-foreground min-w-[80px] text-center">
            {pageNumber} / {numPages || '...'}
          </span>
          <Button
            variant="ghost"
            size="sm"
            onClick={goToNextPage}
            disabled={pageNumber >= (numPages || 1)}
            className="h-8 w-8 p-0"
          >
            <ChevronRight className="w-4 h-4" />
          </Button>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="ghost" size="sm" onClick={zoomOut} disabled={scale <= 0.5} className="h-8 w-8 p-0">
            <ZoomOut className="w-4 h-4" />
          </Button>
          <span className="text-sm text-muted-foreground min-w-[50px] text-center">{Math.round(scale * 100)}%</span>
          <Button variant="ghost" size="sm" onClick={zoomIn} disabled={scale >= 3} className="h-8 w-8 p-0">
            <ZoomIn className="w-4 h-4" />
          </Button>
        </div>
      </div>

      <div className="flex-1 overflow-auto flex justify-center p-4">
        {isLoading && (
          <div className="flex items-center justify-center">
            <div className="animate-spin w-8 h-8 border-2 border-border border-t-primary rounded-full" />
          </div>
        )}
        {pdfDocument && (
          <PdfPage document={pdfDocument} pageNumber={pageNumber} pageWidth={pageWidth} />
        )}
      </div>
    </div>
  );
});

PdfPreview.displayName = 'PdfPreview';

export default PdfPreview;
