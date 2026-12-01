/**
 * [INPUT]
 * - columnRef: 消息列容器
 *
 * [OUTPUT]
 * - useMessageInputWidth: 把消息列宽度写入 `--message-input-width`，输入框据此与消息列同宽
 *
 * [POS]
 * Chat 的布局同步层。跟随消息列的尺寸变化：窗口缩放、侧栏与右侧面板开合、首次布局稳定后的宽度变化都会同步，
 * 宽度没变（如流式输出只让列变高）时不写入；测不到宽度时回落到 740px。
 */

import { useEffect, type RefObject } from 'react';

const WIDTH_VARIABLE = '--message-input-width';
const FALLBACK_WIDTH_PX = 740;

export function useMessageInputWidth(columnRef: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const column = columnRef.current;
    if (!column) {
      return;
    }
    const rootStyle = document.documentElement.style;
    const publishWidth = () => {
      const width = `${column.scrollWidth || FALLBACK_WIDTH_PX}px`;
      if (rootStyle.getPropertyValue(WIDTH_VARIABLE) !== width) {
        rootStyle.setProperty(WIDTH_VARIABLE, width);
      }
    };
    // Observing reports the column's first size by itself, so there is no separate first measurement.
    const observer = new ResizeObserver(publishWidth);
    observer.observe(column);
    return () => observer.disconnect();
  }, [columnRef]);
}
