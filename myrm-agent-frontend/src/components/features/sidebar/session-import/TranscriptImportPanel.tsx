'use client';

/**
 * [INPUT]
 * - mode: `upload` (a session file) or `paste` (its text)
 * - onImported: the conversation was brought in
 * - onCancel: close the dialog
 * - @/services/sessionImport::importTranscriptFile, importTranscriptJson (POS: bring a session file's content into a chat)
 *
 * [OUTPUT]
 * - TranscriptImportPanel: the drop zone or the text box of a session saved elsewhere, and the button that brings it in
 *
 * [POS]
 * For a conversation that is not on this computer: a session file of Claude Code or Hermes Agent, uploaded or pasted. The
 * file and the text are both kept while the user moves between the two, and the button waits for one of them.
 */

import { useRef, useState } from 'react';
import { useLocale, useTranslations } from 'next-intl';
import { CheckCircle2, Loader2, UploadCloud } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/primitives/button';
import { cn } from '@/lib/utils/classnameUtils';
import { importTranscriptFile, importTranscriptJson, type ImportTranscriptResult } from '@/services/sessionImport';
import type { ImportDone } from './ImportDoneCard';

export interface TranscriptImportPanelProps {
  mode: 'upload' | 'paste';
  onImported: (done: ImportDone) => void;
  onCancel: () => void;
}

const TRANSCRIPT_FILE = /\.jsonl?$/i;

export function TranscriptImportPanel({ mode, onImported, onCancel }: TranscriptImportPanelProps) {
  const t = useTranslations('chat.import');
  const tCommon = useTranslations('common');
  const locale = useLocale();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [rawText, setRawText] = useState('');
  const [isDragging, setIsDragging] = useState(false);
  const [loading, setLoading] = useState(false);

  const handleDragOver = (event: React.DragEvent) => {
    event.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = (event: React.DragEvent) => {
    event.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (event: React.DragEvent) => {
    event.preventDefault();
    setIsDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (!file) {
      return;
    }
    if (TRANSCRIPT_FILE.test(file.name)) {
      setSelectedFile(file);
    } else {
      toast.error(t('invalidFileType'));
    }
  };

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) {
      setSelectedFile(file);
    }
  };

  const canImport = mode === 'upload' ? selectedFile !== null : rawText.trim() !== '';

  const executeImport = async () => {
    setLoading(true);
    try {
      const result: ImportTranscriptResult =
        mode === 'upload' && selectedFile
          ? await importTranscriptFile(selectedFile)
          : await importTranscriptJson({ raw_content: rawText });
      toast.success(t('successToast', { count: result.turns_count }));
      onImported({ kind: 'transcript', title: result.title, chatId: result.chat_id, rounds: result.turns_count });
    } catch (error: unknown) {
      toast.error(error instanceof Error ? error.message : t('importFailed'));
    } finally {
      setLoading(false);
    }
  };

  const size = selectedFile
    ? new Intl.NumberFormat(locale, { style: 'unit', unit: 'kilobyte', maximumFractionDigits: 1 }).format(
        selectedFile.size / 1024,
      )
    : null;

  return (
    <div className="space-y-5">
      {mode === 'upload' ? (
        <>
          <input
            ref={fileInputRef}
            data-testid="import-file-input"
            type="file"
            accept=".json,.jsonl"
            aria-label={t('tabUpload')}
            className="hidden"
            onChange={handleFileChange}
          />
          <button
            type="button"
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
            className={cn(
              'block w-full cursor-pointer rounded-xl border-2 border-dashed p-8 text-center transition-colors duration-200',
              isDragging
                ? 'border-primary bg-primary/5'
                : selectedFile
                  ? 'border-primary/50 bg-primary/5'
                  : 'border-border/60 hover:border-border hover:bg-muted/30',
            )}
          >
            <span className="flex flex-col items-center gap-2">
              <span className="flex h-12 w-12 items-center justify-center rounded-full border border-border/50 bg-muted/60 text-muted-foreground">
                <UploadCloud className="h-6 w-6" />
              </span>
              {selectedFile ? (
                <span className="block space-y-1">
                  <span className="block text-sm font-semibold text-foreground">{selectedFile.name}</span>
                  <span className="block text-xs text-muted-foreground">
                    {size} · {t('clickToChange')}
                  </span>
                </span>
              ) : (
                <span className="block space-y-1">
                  <span className="block text-sm font-medium text-foreground">{t('dropHint')}</span>
                  <span className="block text-xs text-muted-foreground">{t('formatHint')}</span>
                </span>
              )}
            </span>
          </button>
        </>
      ) : (
        <textarea
          data-testid="import-paste-textarea"
          aria-label={t('tabPaste')}
          value={rawText}
          onChange={(event) => setRawText(event.target.value)}
          placeholder={t('pastePlaceholder')}
          rows={8}
          className="w-full resize-none rounded-xl border border-border/60 bg-card p-3 font-mono text-base text-foreground focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary md:text-xs"
        />
      )}

      <div className="flex justify-end gap-2.5">
        <Button type="button" variant="outline" size="sm" onClick={onCancel} disabled={loading}>
          {tCommon('cancel')}
        </Button>
        <Button
          type="button"
          size="sm"
          data-testid="import-submit-btn"
          onClick={() => void executeImport()}
          disabled={loading || !canImport}
        >
          {loading ? <Loader2 className="animate-spin" /> : <CheckCircle2 />}
          <span>{loading ? t('processing') : t('startImport')}</span>
        </Button>
      </div>
    </div>
  );
}
