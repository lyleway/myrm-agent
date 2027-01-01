/**
 * [INPUT]
 * - native img element (POS: browser image decoding/layout)
 *
 * [OUTPUT]
 * - default Image: plain img wrapper translating fill/priority props into inline styles
 *
 * [POS]
 * The Tauri desktop build and this static SPA serve images directly without an optimizer; fill/layout props are
 * translated to inline styles that keep the same box model.
 */

import type { CSSProperties, ImgHTMLAttributes } from 'react';

interface ImageProps extends Omit<ImgHTMLAttributes<HTMLImageElement>, 'src'> {
  src: string;
  alt: string;
  fill?: boolean;
  priority?: boolean;
  unoptimized?: boolean;
  width?: number | `${number}`;
  height?: number | `${number}`;
  quality?: number;
  loader?: unknown;
  placeholder?: unknown;
  blurDataURL?: string;
  sizes?: string;
  onLoadingComplete?: () => void;
}

export default function Image({
  alt,
  fill,
  priority,
  unoptimized: _unoptimized,
  quality: _quality,
  loader: _loader,
  placeholder: _placeholder,
  blurDataURL: _blurDataURL,
  sizes: _sizes,
  onLoadingComplete: _onLoadingComplete,
  loading,
  style,
  ...rest
}: ImageProps) {
  const fillStyle: CSSProperties = fill
    ? { position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }
    : {};
  return (
    <img
      {...rest}
      alt={alt}
      loading={loading ?? (priority ? 'eager' : 'lazy')}
      decoding="async"
      style={{ ...fillStyle, ...style }}
    />
  );
}
