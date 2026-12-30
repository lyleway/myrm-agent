/**
 * [INPUT]
 * - reactCodeProcessor (POS: React 代码合法性判断与 App 包装)
 * - previewCompiler::compilePreviewCode (POS: 离线 TSX/JSX 编译与白名单依赖门禁)
 *
 * [OUTPUT]
 * - useReactPreview: React 预览核心逻辑 Hook（代码校验、包装、编译结果与错误文案）。
 *
 * [POS]
 * React 预览 Hook。为 ReactPreview 组件提供纯计算逻辑，无 UI 状态。
 */

import { useMemo } from 'react';
import { isValidReactCode, wrapCodeAsApp } from '@/lib/utils/reactCodeProcessor';
import { compilePreviewCode } from '@/components/features/artifacts/preview-runtime/previewCompiler';

interface UseReactPreviewParams {
  code: string;
  filename: string;
  t: (key: string) => string;
}

export function useReactPreview({ code, filename, t }: UseReactPreviewParams) {
  const errorLabels = useMemo(
    () => ({
      renderError: t('reactPreview.renderError'),
      renderErrorHint: t('reactPreview.renderErrorHint'),
      retry: t('reactPreview.retry'),
    }),
    [t],
  );

  const isValid = useMemo(() => isValidReactCode(code), [code]);

  const compileResult = useMemo(() => {
    if (!isValid) {
      return null;
    }
    return compilePreviewCode(wrapCodeAsApp(code, filename));
  }, [code, filename, isValid]);

  return { isValid, compileResult, errorLabels };
}
