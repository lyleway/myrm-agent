/**
 * [INPUT]
 * - ./useKanbanAttachmentUpload::KanbanAttachment (POS: 已上传的附件)
 * - next-intl::useTranslations (POS: 国际化翻译)
 *
 * [OUTPUT]
 * - KanbanAttachmentField (default): 新增任务表单里的「添加附件」入口与已选附件的小标签
 *
 * [POS]
 * 受控的纯展示：选文件交给 `onFileChange`，移除交给 `onRemove`，上传本身由 `useKanbanAttachmentUpload` 负责。
 */
'use client';

import type { ChangeEvent } from 'react';
import { Paperclip, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import type { KanbanAttachment } from './useKanbanAttachmentUpload';

interface KanbanAttachmentFieldProps {
  attachments: KanbanAttachment[];
  onFileChange: (e: ChangeEvent<HTMLInputElement>) => void;
  onRemove: (fileId: string) => void;
}

export default function KanbanAttachmentField({ attachments, onFileChange, onRemove }: KanbanAttachmentFieldProps) {
  const t = useTranslations('kanban');

  return (
    <div>
      <label className="flex items-center gap-1 text-[10px] text-primary/70 hover:text-primary transition-colors cursor-pointer">
        <Paperclip size={10} />
        <span>{t('attachFile')}</span>
        <input
          type="file"
          multiple
          onChange={onFileChange}
          className="hidden"
          data-testid="kanban-create-attachment-input"
          accept=".png,.jpg,.jpeg,.gif,.webp,.bmp,.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.csv,.md,.json"
        />
        {attachments.length > 0 && (
          <span className="ml-1 px-1 py-0.5 rounded bg-primary/10 text-primary">{attachments.length}</span>
        )}
      </label>
      {attachments.length > 0 && (
        <div className="mt-1 flex flex-wrap gap-1">
          {attachments.map((att) => (
            <span
              key={att.file_id}
              className="inline-flex items-center gap-0.5 text-[10px] px-1.5 py-0.5 rounded bg-muted/50 border"
            >
              <span className="truncate max-w-[100px]">{att.filename}</span>
              <button
                type="button"
                onClick={() => onRemove(att.file_id)}
                aria-label={t('removeAttachment')}
                className="text-muted-foreground hover:text-foreground"
                data-testid={`kanban-create-attachment-remove-${att.file_id}`}
              >
                <X size={10} />
              </button>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
