/**
 * [INPUT]
 * - pele/lazy::renderAsync (POS: 按图类型懒加载的 Mermaid 兼容渲染器)
 * - markdown-render-tools/mermaid-theme::MERMAID_FONT_FAMILY (POS: 图表字体 SSOT)
 *
 * [OUTPUT]
 * - useLazyPele: 懒加载 Pele 渲染器与加载态；返回 (code) => Promise<{ svg, width, height }>。
 *
 * [POS]
 * 图表渲染不再加载 mermaid.js：Pele 无运行时依赖、同步布局、无共享临时 DOM；
 * 通过 pele/lazy 按图类型动态加载，保持首屏不承担重图表库成本。
 */
import { useEffect, useState } from 'react';
import { MERMAID_FONT_FAMILY } from '@/components/features/markdown-render-tools/mermaid-theme';

export interface PeleRenderOutput {
  svg: string;
  width: number;
  height: number;
}

export type PeleRender = (code: string) => Promise<PeleRenderOutput>;

export function useLazyPele() {
  const [renderer, setRenderer] = useState<PeleRender | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let mounted = true;
    import('pele/lazy')
      .then((mod) => {
        if (mounted) {
          setRenderer(() => async (code: string) => {
            const result = await mod.renderAsync(code, {
              fontFamily: MERMAID_FONT_FAMILY,
              fontSize: 14,
              links: false,
              images: false,
              responsive: false,
            });
            return { svg: result.svg, width: result.width, height: result.height };
          });
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        console.error('Failed to load Pele renderer:', err);
        if (mounted) {
          setLoading(false);
        }
      });

    return () => {
      mounted = false;
    };
  }, []);

  return { renderer, loading };
}
