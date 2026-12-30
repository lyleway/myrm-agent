
import React, { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'use-intl';
import { parseCsv } from './CsvParser';
import DataGrid from './DataGrid';
import { getStorageUrl } from '@/lib/api';

interface SpreadsheetPreviewProps {
  content: string;
  filename: string;
  previewUrl?: string;
  artifactId?: string;
}

const MAX_ROWS = 10_000;

interface SheetData {
  name: string;
  headers: string[];
  rows: string[][];
  totalRows: number;
}

interface SheetPreview {
  headers: string[];
  rows: string[][];
  totalRows: number;
}

interface WorkerMessage {
  id: number;
  ok: boolean;
  kind?: 'names' | 'sheet';
  names?: string[];
  headers?: string[];
  rows?: string[][];
  totalRows?: number;
  error?: string;
}

const XlsxViewer: React.FC<{ url: string; filename: string; artifactId?: string }> = memo(
  ({ url, filename, artifactId }) => {
    const t = useTranslations('artifacts.spreadsheet');
    const [sheetNames, setSheetNames] = useState<string[]>([]);
    const [activeSheet, setActiveSheet] = useState(0);
    const [sheetData, setSheetData] = useState<SheetPreview | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const workerRef = useRef<Worker | null>(null);
    const requestIdRef = useRef(0);
    const pendingSheetRef = useRef<string | null>(null);
    const cacheRef = useRef(new Map<string, SheetPreview>());

    const requestSheet = useCallback((worker: Worker, name: string) => {
      const cached = cacheRef.current.get(name);
      if (cached) {
        setSheetData(cached);
        setLoading(false);
        return;
      }
      pendingSheetRef.current = name;
      const id = ++requestIdRef.current;
      setLoading(true);
      worker.postMessage({ id, kind: 'sheet', sheetName: name, maxRows: MAX_ROWS });
    }, []);

    useEffect(() => {
      let cancelled = false;
      cacheRef.current.clear();
      pendingSheetRef.current = null;
      setSheetNames([]);
      setActiveSheet(0);
      setSheetData(null);
      setLoading(true);
      setError(null);

      const worker = new Worker(new URL('./xlsx.worker.ts', import.meta.url), { type: 'module' });
      workerRef.current = worker;
      worker.onmessage = (event: MessageEvent<WorkerMessage>) => {
        if (cancelled) {
          return;
        }
        const message = event.data;
        if (!message.ok) {
          setError(message.error ?? 'Unknown spreadsheet error');
          setLoading(false);
          return;
        }
        if (message.kind === 'names') {
          const names = message.names ?? [];
          setSheetNames(names);
          if (names[0]) {
            requestSheet(worker, names[0]);
          } else {
            setLoading(false);
          }
          return;
        }
        if (message.kind === 'sheet' && pendingSheetRef.current) {
          const preview: SheetPreview = {
            headers: message.headers ?? [],
            rows: message.rows ?? [],
            totalRows: message.totalRows ?? 0,
          };
          cacheRef.current.set(pendingSheetRef.current, preview);
          setSheetData(preview);
          setLoading(false);
        }
      };
      worker.onerror = () => {
        if (cancelled) {
          return;
        }
        setError('Spreadsheet worker failed');
        setLoading(false);
      };

      const load = async () => {
        try {
          const res = await fetch(url);
          if (!res.ok) {
            throw new Error(`Failed to fetch: ${res.status}`);
          }
          const buffer = await res.arrayBuffer();
          if (cancelled) {
            return;
          }
          worker.postMessage({ id: ++requestIdRef.current, kind: 'parse', buffer }, [buffer]);
        } catch (err) {
          if (!cancelled) {
            setError(err instanceof Error ? err.message : String(err));
            setLoading(false);
          }
        }
      };
      void load();

      return () => {
        cancelled = true;
        worker.terminate();
        workerRef.current = null;
      };
    }, [url, requestSheet]);

    const selectSheet = useCallback(
      (index: number, name: string) => {
        setActiveSheet(index);
        const worker = workerRef.current;
        if (worker) {
          requestSheet(worker, name);
        }
      },
      [requestSheet],
    );

    if (error) {
      return (
        <div className="h-full flex flex-col items-center justify-center gap-2 p-4">
          <p className="text-sm text-destructive-text">
            {t('loadError')} {filename}
          </p>
          <p className="text-xs text-muted-foreground">{error}</p>
        </div>
      );
    }

    if (!sheetData) {
      if (loading) {
        return (
          <div className="h-full flex items-center justify-center">
            <div className="animate-spin w-8 h-8 border-2 border-border border-t-primary rounded-full" />
          </div>
        );
      }
      return (
        <div className="h-full flex flex-col items-center justify-center gap-2 p-4">
          <p className="text-sm text-muted-foreground">{t('noData')}</p>
        </div>
      );
    }

    const currentName = sheetNames[activeSheet] ?? '';
    return (
      <div className="flex flex-col h-full">
        {sheetNames.length > 1 && (
          <div className="shrink-0 flex border-b border-border overflow-x-auto bg-muted/50">
            {sheetNames.map((name, i) => (
              <button
                key={name}
                onClick={() => selectSheet(i, name)}
                className={`px-3 py-1.5 text-[11px] border-r border-border whitespace-nowrap transition-colors ${
                  i === activeSheet
                    ? 'bg-background text-foreground font-medium'
                    : 'text-muted-foreground hover:bg-muted/80'
                }`}
              >
                {name}
              </button>
            ))}
          </div>
        )}
        <div className="flex-1 min-h-0 relative">
          {loading && sheetData && (
            <div className="absolute inset-0 z-20 flex items-center justify-center bg-background/70">
              <div className="animate-spin w-6 h-6 border-2 border-border border-t-primary rounded-full" />
            </div>
          )}
          <DataGrid
            headers={sheetData.headers}
            rows={sheetData.rows}
            totalRows={sheetData.totalRows}
            filename={filename}
            sheetName={currentName}
            artifactId={artifactId}
          />
        </div>
      </div>
    );
  },
);
XlsxViewer.displayName = 'XlsxViewer';

const CsvViewer: React.FC<{ content: string; filename?: string; artifactId?: string }> = memo(
  ({ content, filename, artifactId }) => {
    const t = useTranslations('artifacts.spreadsheet');
    const parsed = useMemo(() => parseCsv(content, MAX_ROWS), [content]);

    if (parsed.headers.length === 0) {
      return (
        <div className="h-full flex items-center justify-center">
          <p className="text-sm text-muted-foreground">{t('noData')}</p>
        </div>
      );
    }

    return (
      <DataGrid
        headers={parsed.headers}
        rows={parsed.rows}
        totalRows={parsed.totalRows}
        filename={filename}
        artifactId={artifactId}
      />
    );
  },
);
CsvViewer.displayName = 'CsvViewer';

const SpreadsheetPreview: React.FC<SpreadsheetPreviewProps> = memo(({ content, filename, previewUrl, artifactId }) => {
  const t = useTranslations('artifacts.spreadsheet');
  const isXlsx = /\.(xlsx|xls)$/i.test(filename);

  if (isXlsx) {
    if (previewUrl) {
      return <XlsxViewer url={getStorageUrl(previewUrl)} filename={filename} artifactId={artifactId} />;
    }
    return (
      <div className="h-full flex flex-col items-center justify-center gap-2 p-4">
        <p className="text-sm text-muted-foreground">{t('noData')}</p>
      </div>
    );
  }

  return <CsvViewer content={content} filename={filename} artifactId={artifactId} />;
});

SpreadsheetPreview.displayName = 'SpreadsheetPreview';
export default SpreadsheetPreview;
