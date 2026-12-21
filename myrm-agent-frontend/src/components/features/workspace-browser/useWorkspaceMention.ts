/**
 * Referencing a workspace file or folder from the composer
 *
 * [INPUT]
 * - workspace: Root of the workspace the entries belong to
 * - @/lib/utils/pathValidation::workspaceRelativePath (POS: the workspace-relative name the server resolves)
 * - @/store/useChatStore::addMentionReference (POS: the references the next message carries)
 * - @/store/useWorkspaceDraftStore::keptDraft (POS: unsaved editor text kept for a workspace file)
 *
 * [OUTPUT]
 * - useWorkspaceMention: A stable `mention(entry)` that adds a `workspace_file` or `workspace_folder` reference
 *
 * [POS]
 * The one way a workspace entry becomes a reference, shared by the tree row, the right-click menu and the preview
 * header. A reference is a position, not a snapshot: the server reads the saved file when the message is sent, so a
 * file with unsaved edits says so. An entry the workspace root cannot be cut from is refused with a notice and adds
 * nothing. Adding the same entry again changes nothing, which the store guarantees.
 */

import { useCallback } from 'react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { workspaceRelativePath } from '@/lib/utils/pathValidation';
import type { FileEntry } from '@/services/chat';
import useChatStore from '@/store/useChatStore';
import { keptDraft } from '@/store/useWorkspaceDraftStore';

export function useWorkspaceMention(workspace: string): (entry: FileEntry) => void {
  const t = useTranslations('workspace');

  return useCallback(
    (entry: FileEntry) => {
      const path = workspaceRelativePath(workspace, entry.path);
      if (path === undefined) {
        toast.error(t('pathOutsideWorkspace'));
        return;
      }

      const isFolder = entry.type === 'directory';
      useChatStore.getState().addMentionReference({
        type: isFolder ? 'workspace_folder' : 'workspace_file',
        label: `@${entry.name}`,
        path,
        source: 'workspace',
        size: entry.size,
      });

      if (!isFolder && keptDraft(workspace, entry.path)) {
        toast.info(t('mentionUnsavedNote'));
      }
    },
    [workspace, t],
  );
}
