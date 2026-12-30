/**
 * [INPUT]
 * - React pointer/wheel/keyboard events (POS: 原生图片查看器交互)
 *
 * [OUTPUT]
 * - ImageLightbox: 无依赖的全屏图片查看器，支持滚轮/双击缩放、拖拽平移、下滑关闭、左右切换与键盘导航。
 *
 * [POS]
 * 用 React state 与 Pointer Events 替代 framer-motion 的 motion value / spring / PanInfo；
 * 缩放围绕指针位置计算，长图未放大时保留原生纵向滚动。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { X, ChevronLeft, ChevronRight } from 'lucide-react';
import { File as FileType } from '@/store/useChatStore';
import { getDisplayUrl } from '@/lib/utils/fileUtils';

interface ImageLightboxProps {
  images: FileType[];
  initialIndex: number;
  onClose: () => void;
  layoutIdPrefix?: string;
}

interface Transform {
  scale: number;
  x: number;
  y: number;
}

const MIN_SCALE = 0.5;
const MAX_SCALE = 5;

export const ImageLightbox: React.FC<ImageLightboxProps> = ({ images, initialIndex, onClose, layoutIdPrefix = '' }) => {
  const [currentIndex, setCurrentIndex] = useState(initialIndex);
  const [isLongImage, setIsLongImage] = useState(false);
  const [transform, setTransform] = useState<Transform>({ scale: 1, x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const transformRef = useRef(transform);
  const dragRef = useRef<{ startX: number; startY: number; lastY: number; lastTime: number } | null>(null);
  const movedRef = useRef(false);

  const isZoomed = transform.scale > 1.05;
  const canDrag = isZoomed || !isLongImage;

  const updateTransform = useCallback((updater: (prev: Transform) => Transform) => {
    setTransform((prev) => {
      const next = updater(prev);
      transformRef.current = next;
      return next;
    });
  }, []);

  const resetTransform = useCallback(() => {
    updateTransform(() => ({ scale: 1, x: 0, y: 0 }));
    setIsLongImage(false);
  }, [updateTransform]);

  const handlePrevious = useCallback(
    (e?: React.MouseEvent) => {
      e?.stopPropagation();
      setCurrentIndex((prev) => (prev > 0 ? prev - 1 : images.length - 1));
      resetTransform();
    },
    [images.length, resetTransform],
  );

  const handleNext = useCallback(
    (e?: React.MouseEvent) => {
      e?.stopPropagation();
      setCurrentIndex((prev) => (prev < images.length - 1 ? prev + 1 : 0));
      resetTransform();
    },
    [images.length, resetTransform],
  );

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose();
      }
      if (e.key === 'ArrowLeft') {
        handlePrevious();
      }
      if (e.key === 'ArrowRight') {
        handleNext();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose, handlePrevious, handleNext]);

  const currentImage = images[currentIndex];
  const src = useMemo(() => (currentImage ? getDisplayUrl(currentImage) : ''), [currentImage]);

  const handleImageLoad = (e: React.SyntheticEvent<HTMLImageElement>) => {
    const img = e.currentTarget;
    setIsLongImage(img.naturalHeight > img.naturalWidth * 2.5);
  };

  const zoomAtPointer = useCallback(
    (newScale: number, clientX: number, clientY: number) => {
      const current = transformRef.current;
      const clamped = Math.max(MIN_SCALE, Math.min(newScale, MAX_SCALE));
      const image = imgRef.current;
      if (!image) {
        updateTransform(() => ({ scale: clamped, x: current.x, y: current.y }));
        return;
      }
      const rect = image.getBoundingClientRect();
      const pointerX = clientX - rect.left - rect.width / 2;
      const pointerY = clientY - rect.top - rect.height / 2;
      const ratio = clamped / current.scale;
      updateTransform(() => ({
        scale: clamped,
        x: current.x + pointerX * (1 - ratio),
        y: current.y + pointerY * (1 - ratio),
      }));
    },
    [updateTransform],
  );

  useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }
    const handleNativeWheel = (event: WheelEvent) => {
      if (isLongImage && transformRef.current.scale === 1) {
        return;
      }
      event.preventDefault();
      const newScale = Math.max(MIN_SCALE, Math.min(transformRef.current.scale - event.deltaY * 0.005, MAX_SCALE));
      zoomAtPointer(newScale, event.clientX, event.clientY);
    };
    container.addEventListener('wheel', handleNativeWheel, { passive: false });
    return () => container.removeEventListener('wheel', handleNativeWheel);
  }, [isLongImage, zoomAtPointer]);

  const handleDoubleClick = (event: React.MouseEvent) => {
    event.stopPropagation();
    if (transformRef.current.scale > 1) {
      resetTransform();
    } else {
      zoomAtPointer(2.5, event.clientX, event.clientY);
    }
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLElement>) => {
    if (!canDrag || (event.pointerType === 'mouse' && event.button !== 0)) {
      return;
    }
    event.currentTarget.setPointerCapture(event.pointerId);
    dragRef.current = { startX: event.clientX, startY: event.clientY, lastY: event.clientY, lastTime: performance.now() };
    movedRef.current = false;
    setIsDragging(true);
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLElement>) => {
    const drag = dragRef.current;
    if (!drag) {
      return;
    }
    const now = performance.now();
    drag.lastY = event.clientY;
    drag.lastTime = now;
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (Math.abs(dx) + Math.abs(dy) > 4) {
      movedRef.current = true;
    }
    updateTransform((prev) => ({ ...prev, x: prev.scale > 1 ? dx : 0, y: prev.scale > 1 ? dy : 0 }));
  };

  const handlePointerUp = (event: React.PointerEvent<HTMLElement>) => {
    const drag = dragRef.current;
    dragRef.current = null;
    setIsDragging(false);
    if (!drag) {
      return;
    }
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    const current = transformRef.current;
    const offsetY = event.clientY - drag.startY;
    const elapsed = Math.max(performance.now() - drag.lastTime, 1);
    const velocityY = (event.clientY - drag.lastY) / elapsed;
    if (current.scale <= 1 && offsetY > 100 && velocityY > 0.2) {
      onClose();
      return;
    }
    if (current.scale <= 1) {
      updateTransform((prev) => ({ ...prev, x: 0, y: 0 }));
    }
  };

  if (!currentImage || !src) {
    return null;
  }

  const imageStyle: React.CSSProperties = {
    transform: `translate(${transform.x}px, ${transform.y}px) scale(${transform.scale})`,
    transition: isDragging ? 'none' : 'transform 0.15s ease-out',
    touchAction: isZoomed || isLongImage ? 'none' : 'pan-y',
  };

  return (
    <dialog
      open
      className="fixed inset-0 z-[9999] m-0 h-full w-full max-w-none border-0 bg-transparent p-0 backdrop-blur-sm"
      aria-label={currentImage.fileName}
      data-layout-id={`image-${layoutIdPrefix}${currentImage.fileName}`}
    >
      <button
        type="button"
        aria-label={currentImage.fileName}
        tabIndex={-1}
        className="absolute inset-0 cursor-default bg-black/90"
        onClick={onClose}
      />
      <div className="pointer-events-none relative flex h-full w-full items-center justify-center">
        <button
          onClick={(e) => {
            e.stopPropagation();
            onClose();
          }}
          className="pointer-events-auto absolute top-4 right-4 p-2 text-white/70 hover:text-white bg-black/40 hover:bg-black/60 rounded-full transition-colors z-50"
        >
          <X size={24} />
        </button>

        {images.length > 1 && (
          <>
            <button
              onClick={handlePrevious}
              className="pointer-events-auto absolute left-4 p-3 text-white/70 hover:text-white bg-black/40 hover:bg-black/60 rounded-full transition-colors z-50"
            >
              <ChevronLeft size={32} />
            </button>
            <button
              onClick={handleNext}
              className="pointer-events-auto absolute right-4 p-3 text-white/70 hover:text-white bg-black/40 hover:bg-black/60 rounded-full transition-colors z-50"
            >
              <ChevronRight size={32} />
            </button>
            <div className="absolute bottom-4 left-1/2 -translate-x-1/2 px-4 py-2 bg-black/60 rounded-full text-white/90 text-sm font-medium tracking-wider z-50">
              {currentIndex + 1} / {images.length}
            </div>
          </>
        )}

        <div
          ref={containerRef}
          className={`pointer-events-auto relative w-full h-full flex ${isLongImage && !isZoomed ? 'items-start overflow-auto' : 'items-center overflow-hidden'} justify-center p-4 md:p-12`}
        >
          <button
            type="button"
            className="pointer-events-auto relative flex h-full w-full items-center justify-center border-0 bg-transparent p-0"
            onDoubleClick={handleDoubleClick}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerUp}
          >
            <img
              ref={imgRef}
              src={src}
              alt={currentImage.fileName}
              onLoad={handleImageLoad}
              draggable={false}
              style={imageStyle}
              className={`
                ${isZoomed || !isLongImage ? 'cursor-grab active:cursor-grabbing' : ''}
                ${!isLongImage ? 'max-w-full max-h-full object-contain' : 'w-full max-w-4xl h-auto object-contain mt-8 mb-8'}
                rounded-full shadow-2xl
              `}
            />
          </button>
        </div>
      </div>
    </dialog>
  );
};
