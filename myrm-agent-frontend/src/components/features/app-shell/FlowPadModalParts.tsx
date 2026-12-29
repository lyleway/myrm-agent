'use client';

import { useEffect, useState } from 'react';
import { X, ChevronDown, ChevronUp } from 'lucide-react';
import { useTranslations } from 'use-intl';
import { type FlowPadCapture } from '@/store/useFlowPadStore';
import { cn } from '@/lib/utils/classnameUtils';
import { REVEAL_ON_HOVER } from '@/lib/utils/a11y';

const MAX_TEXT_PER_CAPTURE = 4000;
const MAX_PREVIEW_TEXT = 200;

export function formatAppshotMessage(captures: FlowPadCapture[]): string {
  if (captures.length === 0) {
    return '';
  }

  const parts: string[] = ['[Appshot Context]'];

  for (const cap of captures) {
    const header = cap.windowTitle ? `**${cap.windowTitle}**` : 'Screen Capture';
    parts.push(`\n---\n${header}`);
    if (cap.selectedText?.trim()) {
      parts.push(`\n[Selected Context - Priority]\n\`\`\`\n${cap.selectedText.trim()}\n\`\`\``);
    }
    if (cap.extractedText.trim()) {
      const maxLen = cap.selectedText?.trim() ? 2000 : MAX_TEXT_PER_CAPTURE;
      const truncated =
        cap.extractedText.length > maxLen ? cap.extractedText.slice(0, maxLen) + '\n...(truncated)' : cap.extractedText;
      parts.push(`\`\`\`\n${truncated}\n\`\`\``);
    }
  }

  return parts.join('\n');
}

export function CapturePreview({
  capture,
  onImageClick,
  onRemove,
  collapseLabel,
}: {
  capture: FlowPadCapture;
  onImageClick: () => void;
  onRemove: () => void;
  collapseLabel: string;
}) {
  const t = useTranslations('flowPad');
  const [textExpanded, setTextExpanded] = useState(false);
  const hasText = capture.extractedText.trim().length > 0;
  const previewText =
    capture.extractedText.length > MAX_PREVIEW_TEXT
      ? capture.extractedText.slice(0, MAX_PREVIEW_TEXT) + '...'
      : capture.extractedText;

  return (
    <div className="flex-shrink-0 w-[200px] rounded-lg border border-border/50 overflow-hidden bg-muted/20 relative group">
      <button
        type="button"
        onClick={onRemove}
        className={cn(
          'absolute top-1 right-1 z-10 h-5 w-5 rounded-full bg-black/60 text-white/80 hover:bg-black/80 hover:text-white flex items-center justify-center transition-opacity',
          REVEAL_ON_HOVER,
        )}
      >
        <X className="w-3 h-3" />
      </button>
      {capture.screenshot && (
        <button
          type="button"
          onClick={onImageClick}
          className="w-full aspect-video bg-black/5 dark:bg-white/5 cursor-pointer hover:opacity-80 transition-opacity"
        >
          {/* oxlint-disable-next-line next/no-img-element -- the capture is an in-memory base64 JPEG, which next/image cannot optimize */}
          <img
            src={`data:image/jpeg;base64,${capture.screenshot}`}
            alt={capture.windowTitle || t('captureAlt')}
            className="w-full h-full object-cover"
          />
        </button>
      )}
      {capture.windowTitle && (
        <div className="px-2 py-1 text-[10px] font-medium text-muted-foreground truncate border-t border-border/30">
          {capture.windowTitle}
        </div>
      )}
      {hasText && (
        <button
          type="button"
          onClick={() => setTextExpanded(!textExpanded)}
          className="w-full px-2 py-1 text-[10px] text-muted-foreground/70 flex items-center gap-1 hover:text-muted-foreground transition-colors border-t border-border/20"
        >
          {textExpanded ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
          <span className="truncate">{textExpanded ? collapseLabel : previewText}</span>
        </button>
      )}
      {hasText && textExpanded && (
        <div className="px-2 py-1 text-[10px] text-muted-foreground/60 max-h-24 overflow-y-auto whitespace-pre-wrap break-words border-t border-border/20">
          {capture.extractedText}
        </div>
      )}
    </div>
  );
}

export function ImageLightbox({ src, alt, onClose }: { src: string; alt: string; onClose: () => void }) {
  useEffect(() => {
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        e.preventDefault();
        onClose();
      }
    };
    // The window's capture phase runs before the document's, where the pad dialog listens for Escape; stopping the
    // event here lets the first Escape close only the lightbox.
    window.addEventListener('keydown', handleEsc, true);
    return () => window.removeEventListener('keydown', handleEsc, true);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-[300] flex items-center justify-center bg-black/70 backdrop-blur-sm"
      onClick={onClose}
      role="presentation"
    >
      <button type="button" className="absolute top-4 right-4 text-white/80 hover:text-white" onClick={onClose}>
        <X className="w-6 h-6" />
      </button>
      {/* oxlint-disable-next-line next/no-img-element, jsx-a11y/click-events-have-key-events, jsx-a11y/no-noninteractive-element-interactions -- the source is an in-memory base64 JPEG that next/image cannot optimize; the click handler is a propagation barrier only, the image is not interactive */}
      <img
        src={src}
        alt={alt}
        className="max-w-[90vw] max-h-[90vh] object-contain rounded-lg shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      />
    </div>
  );
}
