/**
 * [INPUT]
 * - use-intl: useTranslations
 * - prototypeCanvasTypes: PrototypeViewport
 * - ../preview-runtime/previewRuntimeAssets::loadPreviewTailwindAsset (POS: 本地离线 Tailwind JIT 源码)
 * - ../preview-runtime/previewDocuments::buildLivePrototypeSrcdoc (POS: 严格 CSP srcdoc)
 *
 * [OUTPUT]
 * - LivePrototypeSandbox: Sandboxed interactive previewer for UI prototypes with click-and-comment element picking
 *
 * [POS]
 * Secure interactive sandbox for Intent-to-Prototype Canvas (Item 46 P0).
 * Uses local offline Tailwind browser JIT and strict CSP with no external CDN or network access.
 */

import React, { memo, useRef, useEffect, useMemo, useState, useCallback } from 'react';
import { useTranslations } from 'use-intl';
import type { PrototypeViewport } from './prototypeCanvasTypes';
import { loadPreviewTailwindAsset } from '../preview-runtime/previewRuntimeAssets';
import { buildLivePrototypeSrcdoc } from '../preview-runtime/previewDocuments';

interface SelectedElementPayload {
  tag: string;
  selector: string;
  rect: {
    x: number;
    y: number;
    width: number;
    height: number;
  };
}

interface LivePrototypeSandboxProps {
  content: string; // HTML source or synthesized intent markup
  viewport: PrototypeViewport;
  isAnnotating: boolean;
  onElementSelect?: (element: SelectedElementPayload) => void;
  className?: string;
}

const VIEWPORT_WIDTHS: Record<PrototypeViewport, string> = {
  desktop: 'w-full max-w-[1200px]',
  tablet: 'w-[768px] max-w-full',
  mobile: 'w-[375px] max-w-full',
};

export const LivePrototypeSandbox: React.FC<LivePrototypeSandboxProps> = memo(({
  content,
  viewport,
  isAnnotating,
  onElementSelect,
  className = '',
}) => {
  const t = useTranslations('prototypeCanvas');
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const [tailwindSource, setTailwindSource] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void loadPreviewTailwindAsset()
      .then((source) => {
        if (!cancelled) {
          setTailwindSource(source);
        }
      })
      .catch(() => {
        // Keep the strict CSP document usable even if the local asset cannot be read.
        if (!cancelled) {
          setTailwindSource('');
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const compiledSrcDoc = useMemo(
    () =>
      tailwindSource === null
        ? ''
        : buildLivePrototypeSrcdoc({ content, isAnnotating, tailwindSource }),
    [content, isAnnotating, tailwindSource],
  );

  // Handle postMessage events from the sandboxed iframe
  const handleWindowMessage = useCallback((event: MessageEvent) => {
    if (event.source !== iframeRef.current?.contentWindow) {
      return;
    }
    if (!event.data || event.data.type !== 'MYRM_PROTOTYPE_PICK') {
      return;
    }

    if (onElementSelect && event.data.selector && event.data.rect) {
      onElementSelect({
        tag: String(event.data.tag || 'element'),
        selector: String(event.data.selector),
        rect: {
          x: Number(event.data.rect.x || 0),
          y: Number(event.data.rect.y || 0),
          width: Number(event.data.rect.width || 0),
          height: Number(event.data.rect.height || 0),
        },
      });
    }
  }, [onElementSelect]);

  useEffect(() => {
    window.addEventListener('message', handleWindowMessage);
    return () => {
      window.removeEventListener('message', handleWindowMessage);
    };
  }, [handleWindowMessage]);

  // Sync annotating state with iframe via postMessage
  useEffect(() => {
    if (iframeRef.current && iframeRef.current.contentWindow) {
      iframeRef.current.contentWindow.postMessage(
        {
          type: 'MYRM_SET_ANNOTATING',
          enabled: isAnnotating,
        },
        '*'
      );
    }
  }, [isAnnotating]);

  return (
    <div
      data-testid="live-prototype-sandbox-root"
      className={`h-full w-full flex justify-center items-start overflow-auto p-4 transition-all ${className}`}
    >
      <div
        data-testid={`prototype-frame-${viewport}`}
        className={`${VIEWPORT_WIDTHS[viewport]} h-[820px] max-h-full bg-white dark:bg-slate-900 rounded-xl shadow-2xl border border-slate-200/80 dark:border-slate-800 overflow-hidden flex flex-col transition-all relative`}
      >
        {/* Device Frame Header */}
        <div className="h-8 bg-slate-100 dark:bg-slate-800/80 border-b border-slate-200 dark:border-slate-700/60 px-3 flex items-center justify-between shrink-0 select-none">
          <div className="flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full bg-red-400 inline-block" />
            <span className="w-2.5 h-2.5 rounded-full bg-amber-400 inline-block" />
            <span className="w-2.5 h-2.5 rounded-full bg-emerald-400 inline-block" />
          </div>
          <div className="text-[11px] font-mono text-slate-400 truncate max-w-[200px]">
            prototype://live-canvas/{viewport}
          </div>
          <div className="w-10" />
        </div>

        {/* Sandboxed Iframe Container */}
        {tailwindSource === null ? (
          <div className="w-full flex-1 bg-white" aria-hidden="true" />
        ) : (
          <iframe
            ref={iframeRef}
            data-testid="prototype-sandboxed-iframe"
            title={t('sandboxIframeTitle')}
            srcDoc={compiledSrcDoc}
            sandbox="allow-scripts allow-forms"
            referrerPolicy="no-referrer"
            className="w-full flex-1 border-none bg-white select-text"
          />
        )}
      </div>
    </div>
  );
});

LivePrototypeSandbox.displayName = 'LivePrototypeSandbox';
