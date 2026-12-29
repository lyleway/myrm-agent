'use client';

import React, { useEffect, useRef, useState } from 'react';
import { useTranslations } from 'use-intl';

interface VisualDesktopProps {
  wsUrl: string;
  className?: string;
  onReconnect?: () => void;
  /** Watch only: mouse and keyboard stay local until the person takes control. */
  viewOnly?: boolean;
}

type NoVNCClient = {
  addEventListener: (type: 'connect' | 'disconnect', listener: () => void) => void;
  disconnect: () => void;
  scaleViewport: boolean;
  resizeSession: boolean;
  viewOnly: boolean;
};

export const VisualDesktop: React.FC<VisualDesktopProps> = ({ wsUrl, className, onReconnect, viewOnly = false }) => {
  const t = useTranslations('billing.vnc');
  const containerRef = useRef<HTMLDivElement>(null);
  const rfbRef = useRef<NoVNCClient | null>(null);
  const viewOnlyRef = useRef(viewOnly);
  const [status, setStatus] = useState<'connecting' | 'connected' | 'disconnected'>('connecting');

  // Switching between watching and driving must not tear the connection down.
  useEffect(() => {
    viewOnlyRef.current = viewOnly;
    if (rfbRef.current) {
      rfbRef.current.viewOnly = viewOnly;
    }
  }, [viewOnly]);

  useEffect(() => {
    if (!containerRef.current) {
      return;
    }

    let mounted = true;

    const initRFB = async () => {
      try {
        const { default: RFB } = await import('@novnc/novnc');

        if (!mounted || !containerRef.current) {
          return;
        }

        rfbRef.current = new RFB(containerRef.current, wsUrl, {
          credentials: { password: '' },
        }) as NoVNCClient;

        rfbRef.current.addEventListener('connect', () => {
          if (mounted) {
            setStatus('connected');
          }
        });
        rfbRef.current.addEventListener('disconnect', () => {
          if (mounted) {
            setStatus('disconnected');
          }
        });

        rfbRef.current.scaleViewport = true;
        rfbRef.current.resizeSession = true;
        rfbRef.current.viewOnly = viewOnlyRef.current;
      } catch (err) {
        console.error('Failed to initialize noVNC:', err);
        if (mounted) {
          setStatus('disconnected');
        }
      }
    };

    initRFB();

    return () => {
      mounted = false;
      if (rfbRef.current) {
        rfbRef.current.disconnect();
      }
    };
  }, [wsUrl]);

  return (
    <div className={`relative bg-black rounded-lg overflow-hidden flex items-center justify-center ${className ?? ''}`}>
      {status !== 'connected' && (
        <div className="absolute inset-0 flex items-center justify-center bg-black/80 text-white z-10">
          <div className="flex flex-col items-center gap-2 px-4 text-center">
            {status === 'connecting' ? (
              <>
                <div className="w-6 h-6 border-2 border-primary border-t-transparent rounded-full animate-spin" />
                <span className="text-sm">{t('connecting')}</span>
              </>
            ) : (
              <>
                {/* The overlay is black in both themes; the theme-aware text red darkens in the light theme and would sink into it. */}
                <span className="text-sm text-red-400">{t('disconnected')}</span>
                {onReconnect ? (
                  <button
                    onClick={onReconnect}
                    className="mt-2 px-3 py-1.5 bg-primary text-primary-foreground text-xs font-medium rounded hover:bg-primary/90 transition-colors"
                  >
                    {t('reconnect')}
                  </button>
                ) : (
                  <span className="text-xs text-white/60">{t('disconnectedHint')}</span>
                )}
              </>
            )}
          </div>
        </div>
      )}
      <div ref={containerRef} className="w-full h-full" />
    </div>
  );
};
