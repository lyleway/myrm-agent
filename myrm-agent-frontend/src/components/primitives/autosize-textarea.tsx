/**
 * [INPUT]
 * - react (POS: 转发 ref 与布局副作用)
 *
 * [OUTPUT]
 * - AutosizeTextarea: 随内容高度自增、受 minRows 与 maxRows 约束的多行输入框。
 *
 * [POS]
 * 替代 react-textarea-autosize 的最小实现：按计算后的行高与内边距测量 scrollHeight，控制在 minRows 与 maxRows 之间；
 * 达到 maxRows 后允许内部滚动，不压缩布局。
 */
import { forwardRef, useCallback, useEffect, useRef } from 'react';
import type { TextareaHTMLAttributes } from 'react';

export interface AutosizeTextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  minRows?: number;
  maxRows?: number;
}

function resizeTextarea(textarea: HTMLTextAreaElement, minRows?: number, maxRows?: number): void {
  const style = window.getComputedStyle(textarea);
  const fontSize = parseFloat(style.fontSize) || 16;
  const lineHeight = parseFloat(style.lineHeight) || fontSize * 1.5;
  const padding = (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0);
  const border = (parseFloat(style.borderTopWidth) || 0) + (parseFloat(style.borderBottomWidth) || 0);
  const minHeight = minRows ? lineHeight * minRows + padding + border : 0;
  const maxHeight = maxRows ? lineHeight * maxRows + padding + border : Number.POSITIVE_INFINITY;

  const previousHeight = textarea.style.height;
  textarea.style.height = 'auto';
  const contentHeight = textarea.scrollHeight + border;
  // jsdom reports scrollHeight 0; keep the natural height instead of collapsing the field.
  if (contentHeight <= 0) {
    textarea.style.height = previousHeight;
    return;
  }
  const clampedHeight = Math.min(Math.max(contentHeight, minHeight), maxHeight);
  textarea.style.height = `${Math.ceil(clampedHeight)}px`;
  const overflowing = contentHeight > maxHeight;
  textarea.style.overflowY = overflowing ? 'auto' : 'hidden';
}

const AutosizeTextarea = forwardRef<HTMLTextAreaElement, AutosizeTextareaProps>(function AutosizeTextarea(
  { minRows, maxRows, value, defaultValue, style, ...props },
  forwardedRef,
) {
  const internalRef = useRef<HTMLTextAreaElement | null>(null);

  const setRef = useCallback((node: HTMLTextAreaElement | null) => {
    internalRef.current = node;
    if (typeof forwardedRef === 'function') {
      forwardedRef(node);
    } else if (forwardedRef) {
      forwardedRef.current = node;
    }
  }, [forwardedRef]);

  const resize = useCallback(() => {
    const textarea = internalRef.current;
    if (textarea) {
      resizeTextarea(textarea, minRows, maxRows);
    }
  }, [minRows, maxRows]);

  useEffect(() => {
    resize();
  }, [resize, value, defaultValue]);

  useEffect(() => {
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, [resize]);

  return (
    <textarea
      {...props}
      ref={setRef}
      rows={minRows}
      value={value}
      defaultValue={defaultValue}
      style={{ ...style, overflowY: 'hidden' }}
      onInput={(event) => {
        resize();
        props.onInput?.(event);
      }}
    />
  );
});

export { AutosizeTextarea };
export default AutosizeTextarea;
