'use client';

import { useCallback, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import {
  defaultAllowAlwaysScope,
  durationToTtlSeconds,
  scopeToAllowAlwaysValue,
} from '@/lib/approval/allowAlwaysScope';
import { buildEditedArgs, hasEditedChanges, initialEditedArgs } from '@/lib/approval/editedArgs';
import {
  extractShellCommand,
  getShellEditInputEntries,
  isShellApprovalTool,
  stripShellApprovalMetadata,
} from '@/lib/approval/shellCommandDisplay';
import type { ApprovalToolCall } from '@/store/useApprovalStore';
import type { ApprovalResolveHandler } from './types';
import { useAllowAlwaysChoice } from './useAllowAlwaysChoice';

interface UseShellEditParams {
  approvalId: string;
  toolCalls: ApprovalToolCall[];
  isSubagentApproval: boolean;
  primaryToolName: string;
  comment: string;
  onResolve: ApprovalResolveHandler;
}

/**
 * Editing of a subagent approval that holds exactly one shell call: the call, its editable
 * arguments, the validation of those edits and the decision they lead to. The edits outlive
 * a cancelled edit session, so reopening the editor shows what the user last typed.
 */
export function useShellEdit({
  approvalId,
  toolCalls,
  isSubagentApproval,
  primaryToolName,
  comment,
  onResolve,
}: UseShellEditParams) {
  const t = useTranslations('toolApproval');
  const [isEditing, setIsEditing] = useState(false);
  const [allowAlwaysInEdit, setAllowAlwaysInEdit] = useState(false);
  const {
    scope: allowAlwaysScopeInEdit,
    setScope: setAllowAlwaysScopeInEdit,
    duration: allowAlwaysDurationInEdit,
    setDuration: setAllowAlwaysDurationInEdit,
  } = useAllowAlwaysChoice(approvalId, primaryToolName);
  const [editValidationErrors, setEditValidationErrors] = useState<string[]>([]);
  const [typed, setTyped] = useState<{ over: Record<string, string>; args: Record<string, string> } | null>(null);

  const singleShellToolCall = useMemo(() => {
    if (!isSubagentApproval || toolCalls.length !== 1) {
      return null;
    }
    const call = toolCalls[0];
    if (!isShellApprovalTool(call.name) || typeof call.args !== 'object' || call.args === null) {
      return null;
    }
    return call;
  }, [isSubagentApproval, toolCalls]);

  const shellInputEntries = useMemo(() => {
    if (!singleShellToolCall || typeof singleShellToolCall.args !== 'object' || singleShellToolCall.args === null) {
      return [] as Array<[string, unknown]>;
    }
    return getShellEditInputEntries(singleShellToolCall.args as Record<string, unknown>);
  }, [singleShellToolCall]);

  const isSingleStringShellParam = shellInputEntries.length === 1 && typeof shellInputEntries[0][1] === 'string';

  const shellCommand = useMemo(() => {
    if (!singleShellToolCall || typeof singleShellToolCall.args !== 'object' || singleShellToolCall.args === null) {
      return '';
    }
    return extractShellCommand(singleShellToolCall.args as Record<string, unknown>);
  }, [singleShellToolCall]);

  // What the user typed belongs to the call it was typed over: another call starts again from its own text.
  const initialArgs = useMemo(() => initialEditedArgs(shellInputEntries), [shellInputEntries]);
  const shellEditedArgs = typed?.over === initialArgs ? typed.args : initialArgs;
  const setShellEditedArgs = useCallback(
    (args: Record<string, string>) => setTyped({ over: initialArgs, args }),
    [initialArgs],
  );

  const editedShellCommand = useMemo(
    () => extractShellCommand(shellEditedArgs as Record<string, unknown>),
    [shellEditedArgs],
  );

  const handleConfirmShellEdit = useCallback(async () => {
    const { args, invalidFields } = buildEditedArgs(
      stripShellApprovalMetadata(singleShellToolCall?.args ?? {}),
      shellEditedArgs,
    );

    if (invalidFields.length > 0) {
      setEditValidationErrors(invalidFields);
      toast.error(t('editValidationError', { fields: invalidFields.join(', ') }));
      return;
    }

    setEditValidationErrors([]);

    const ttlSeconds = allowAlwaysInEdit ? durationToTtlSeconds(allowAlwaysDurationInEdit) : undefined;
    const allowAlwaysValue = !allowAlwaysInEdit
      ? false
      : scopeToAllowAlwaysValue(allowAlwaysScopeInEdit, allowAlwaysDurationInEdit);

    if (hasEditedChanges(shellInputEntries, shellEditedArgs)) {
      await onResolve('edit', comment, undefined, {
        edited_args: args,
        allow_always: allowAlwaysValue,
        ttl_seconds: ttlSeconds,
        guidance: comment || undefined,
      });
    } else {
      await onResolve('approve', comment, undefined, {
        allow_always: allowAlwaysValue || undefined,
        ttl_seconds: ttlSeconds,
        guidance: comment || undefined,
      });
    }

    setIsEditing(false);
    setAllowAlwaysInEdit(false);
    setAllowAlwaysScopeInEdit(defaultAllowAlwaysScope(primaryToolName));
    setAllowAlwaysDurationInEdit('session');
  }, [
    allowAlwaysDurationInEdit,
    allowAlwaysInEdit,
    allowAlwaysScopeInEdit,
    comment,
    onResolve,
    primaryToolName,
    setAllowAlwaysDurationInEdit,
    setAllowAlwaysScopeInEdit,
    shellEditedArgs,
    shellInputEntries,
    singleShellToolCall,
    t,
  ]);

  const cancelEditing = () => {
    setIsEditing(false);
    setAllowAlwaysInEdit(false);
    setEditValidationErrors([]);
  };

  return {
    singleShellToolCall,
    shellCommand,
    isEditing,
    startEditing: () => setIsEditing(true),
    /** The props of the shared edit view that this hook owns. */
    editView: {
      editedArgs: shellEditedArgs,
      setEditedArgs: setShellEditedArgs,
      inputEntries: shellInputEntries,
      isSingleStringParam: isSingleStringShellParam,
      editValidationErrors,
      allowAlwaysInEdit,
      setAllowAlwaysInEdit,
      allowAlwaysScopeInEdit,
      setAllowAlwaysScopeInEdit,
      allowAlwaysDurationInEdit,
      setAllowAlwaysDurationInEdit,
      shellCommand: editedShellCommand,
      onConfirm: handleConfirmShellEdit,
      onCancel: cancelEditing,
    },
  };
}
