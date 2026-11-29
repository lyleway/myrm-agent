/**
 * [INPUT]
 * - @/lib/api::getApiUrl (POS: 上传接口地址；动态导入，只有真的上传时才加载)
 * - next-intl::useTranslations (POS: 国际化翻译)
 * - sonner::toast (POS: 超过上限与上传失败的提示)
 *
 * [OUTPUT]
 * - KanbanAttachment: 已上传、随新任务提交的附件
 * - MAX_ATTACHMENTS: 一个新任务最多带几个附件
 * - useKanbanAttachmentUpload: 新增任务表单的附件上传：选文件、在表单任意处粘贴文件都会上传
 *
 * [POS]
 * 新增任务表单的附件通道。文件逐个上传，部分失败时成功的照常留下并提示失败；一次选多于剩余名额的文件时只收前面的，
 * 并提示上限。粘贴监听挂在表单容器上（`formRef`），所以在标题、描述等任一输入框里粘贴文件都生效。
 */
'use client';

import { useCallback, useEffect, useRef } from 'react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';

export interface KanbanAttachment {
  file_id: string;
  filename: string;
  content_type: string;
}

export const MAX_ATTACHMENTS = 10;

interface UseKanbanAttachmentUploadOptions {
  attachments: KanbanAttachment[];
  onAttachmentsChange: (attachments: KanbanAttachment[]) => void;
}

export function useKanbanAttachmentUpload({ attachments, onAttachmentsChange }: UseKanbanAttachmentUploadOptions) {
  const t = useTranslations('kanban');
  const formRef = useRef<HTMLDivElement>(null);

  const uploadFiles = useCallback(
    async (files: File[]) => {
      if (files.length === 0) {
        return;
      }
      const remaining = MAX_ATTACHMENTS - attachments.length;
      if (remaining <= 0) {
        toast.warning(t('attachmentLimitExceeded'));
        return;
      }
      const toUpload = files.slice(0, remaining);
      if (toUpload.length < files.length) {
        toast.warning(t('attachmentLimitExceeded'));
      }

      const { getApiUrl } = await import('@/lib/api');
      const results = await Promise.allSettled(
        toUpload.map(async (file) => {
          const formData = new FormData();
          formData.append('file', file);
          const resp = await fetch(getApiUrl('/files/upload'), { method: 'POST', body: formData });
          if (!resp.ok) {
            throw new Error(`Upload failed: ${resp.status}`);
          }
          const data = await resp.json();
          return {
            file_id: data.file_id,
            filename: data.filename,
            content_type: data.content_type,
          } as KanbanAttachment;
        }),
      );
      const newAttachments = results
        .filter((r): r is PromiseFulfilledResult<KanbanAttachment> => r.status === 'fulfilled')
        .map((r) => r.value);
      const failedCount = results.filter((r) => r.status === 'rejected').length;
      if (failedCount > 0) {
        toast.error(t('attachmentUploadError'));
      }
      if (newAttachments.length > 0) {
        onAttachmentsChange([...attachments, ...newAttachments]);
      }
    },
    [attachments, onAttachmentsChange, t],
  );

  const handleFileUpload = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(e.target.files || []);
      e.target.value = '';
      uploadFiles(files);
    },
    [uploadFiles],
  );

  useEffect(() => {
    const el = formRef.current;
    if (!el) {
      return;
    }
    const onPaste = (e: Event) => {
      const ce = e as ClipboardEvent;
      const items = Array.from(ce.clipboardData?.items ?? []);
      const files = items
        .filter((item) => item.kind === 'file')
        .map((item) => item.getAsFile())
        .filter((f): f is File => f !== null);
      if (files.length > 0) {
        ce.preventDefault();
        uploadFiles(files);
      }
    };
    el.addEventListener('paste', onPaste);
    return () => el.removeEventListener('paste', onPaste);
  }, [uploadFiles]);

  const removeAttachment = useCallback(
    (fileId: string) => {
      onAttachmentsChange(attachments.filter((a) => a.file_id !== fileId));
    },
    [attachments, onAttachmentsChange],
  );

  return { formRef, handleFileUpload, removeAttachment };
}
