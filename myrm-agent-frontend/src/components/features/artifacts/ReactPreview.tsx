/**
 * [INPUT]
 * - useReactPreview (POS: React 预览核心逻辑：代码验证、包装、离线编译与白名单门禁)
 * - ./preview-runtime/previewRuntimeAssets::loadPreviewRuntimeAssets (POS: 本地离线运行时与 Tailwind JIT 源码)
 * - ./preview-runtime/previewDocuments::buildReactPreviewSrcdoc (POS: 严格 CSP sandbox srcdoc 构造)
 * - ./components/CompileErrorDisplay (POS: 编译/依赖/运行错误展示)
 *
 * [OUTPUT]
 * - ReactPreview: React 组件纯预览器，将 JSX/TSX 代码离线编译并渲染为可交互预览。
 *
 * [POS]
 * 工件 React 预览器。完全离线：不加载远端 bundler、不访问外网 CDN；只允许本地白名单运行库，
 * 用户代码在无 same-origin 的 sandbox iframe 中按 nonce/Blob + 严格 CSP 执行。
 */

import React, { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'use-intl';
import { AlertCircle, Code, Loader2, RotateCcw } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import { CompileErrorDisplay } from './components/CompileErrorDisplay';
import { useReactPreview } from '@/hooks/ui/useReactPreview';
import { loadPreviewRuntimeAssets, type PreviewRuntimeAssets } from './preview-runtime/previewRuntimeAssets';
import { buildReactPreviewSrcdoc, createPreviewNonce } from './preview-runtime/previewDocuments';
import type { PreviewCompileResult } from './preview-runtime/previewCompiler';

interface ReactPreviewProps {
  code: string;
  filename: string;
  isDarkMode?: boolean;
}

const ReactPreview = memo<ReactPreviewProps>(({ code, filename, isDarkMode = false }) => {
  const t = useTranslations('artifacts');
  const { isValid, compileResult, errorLabels } = useReactPreview({ code, filename, t });
  const [assets, setAssets] = useState<PreviewRuntimeAssets | null>(null);
  const [assetError, setAssetError] = useState<string | null>(null);
  const [runtimeFailure, setRuntimeFailure] = useState<{
    compileResult: PreviewCompileResult | null;
    message: string;
  } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const iframeRef = useRef<HTMLIFrameElement>(null);

  useEffect(() => {
    if (!compileResult?.ok) {
      return undefined;
    }
    let cancelled = false;
    setAssetError(null);
    void loadPreviewRuntimeAssets()
      .then((loaded) => {
        if (!cancelled) {
          setAssets(loaded);
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setAssetError(error instanceof Error ? error.message : String(error));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [attempt, compileResult]);

  useEffect(() => {
    const handleMessage = (event: MessageEvent) => {
      if (event.source !== iframeRef.current?.contentWindow) {
        return;
      }
      const data = event.data as { type?: unknown; message?: unknown } | null;
      if (data?.type === 'myrm-preview-error' && typeof data.message === 'string') {
        setRuntimeFailure({ compileResult, message: data.message });
      }
    };
    window.addEventListener('message', handleMessage);
    return () => window.removeEventListener('message', handleMessage);
  }, [compileResult]);

  const retry = useCallback(() => {
    setRuntimeFailure(null);
    setAssetError(null);
    setAttempt((value) => value + 1);
  }, []);

  const srcdoc = useMemo(() => {
    if (!assets || !compileResult?.ok) {
      return '';
    }
    return buildReactPreviewSrcdoc({
      runtimeSource: assets.runtimeSource,
      tailwindSource: assets.tailwindSource,
      compiledCode: compileResult.code,
      nonce: createPreviewNonce(),
      isDarkMode,
    });
  }, [assets, compileResult, isDarkMode]);

  if (!isValid) {
    return (
      <div className="h-full flex flex-col items-center justify-center gap-4 p-6 text-center bg-muted/30">
        <div className="w-16 h-16 rounded-full bg-muted flex items-center justify-center">
          <Code className="w-8 h-8 text-muted-foreground" />
        </div>
        <div>
          <p className="font-medium text-foreground">{t('reactPreview.notReactCode')}</p>
          <p className="text-sm text-muted-foreground mt-1">{t('reactPreview.notReactCodeHint')}</p>
        </div>
      </div>
    );
  }

  if (compileResult && !compileResult.ok) {
    const isDependency = compileResult.kind === 'dependency';
    const message = isDependency
      ? t('reactPreview.unsupportedDependency', { dependency: compileResult.dependency ?? compileResult.error })
      : compileResult.error;
    return (
      <CompileErrorDisplay
        error={message}
        onRetry={retry}
        labels={{
          renderError: t('reactPreview.compileError'),
          renderErrorHint: isDependency ? t('reactPreview.unsupportedDependencyHint') : errorLabels.renderErrorHint,
          retry: errorLabels.retry,
        }}
      />
    );
  }

  const runtimeError = runtimeFailure?.compileResult === compileResult ? runtimeFailure.message : null;
  const displayError = runtimeError ?? assetError;
  if (displayError) {
    return (
      <div className="h-full flex flex-col items-center justify-center gap-4 p-6 text-center">
        <div className="w-16 h-16 rounded-full bg-destructive/10 flex items-center justify-center">
          <AlertCircle className="w-8 h-8 text-destructive-text" />
        </div>
        <div>
          <p className="font-medium text-foreground">{t('reactPreview.renderError')}</p>
          <p className="text-sm text-muted-foreground mt-1 whitespace-pre-wrap break-words max-w-lg">{displayError}</p>
          <p className="text-xs text-muted-foreground mt-2">{errorLabels.renderErrorHint}</p>
        </div>
        <Button variant="outline" size="sm" onClick={retry} className="gap-2">
          <RotateCcw className="w-4 h-4" />
          {errorLabels.retry}
        </Button>
      </div>
    );
  }

  if (!srcdoc) {
    return (
      <div className="h-full flex flex-col items-center justify-center gap-3 text-muted-foreground">
        <Loader2 className="w-5 h-5 animate-spin" />
        <span className="text-sm">{t('reactPreview.loading')}</span>
      </div>
    );
  }

  return (
    <div className="h-full overflow-hidden flex flex-col bg-background">
      <iframe
        key={attempt}
        ref={iframeRef}
        data-testid="react-preview-iframe"
        title={t('reactPreview.preview')}
        srcDoc={srcdoc}
        sandbox="allow-scripts"
        referrerPolicy="no-referrer"
        className={`w-full flex-1 border-none ${isDarkMode ? 'bg-slate-950' : 'bg-white'}`}
      />
    </div>
  );
});

ReactPreview.displayName = 'ReactPreview';

export default ReactPreview;
