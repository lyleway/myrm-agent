'use client';

import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { Pencil } from 'lucide-react';

import { Button } from '@/components/primitives/button';
import { Textarea } from '@/components/primitives/textarea';
import { Label } from '@/components/primitives/label';
import { Input } from '@/components/primitives/input';
import { Checkbox } from '@/components/primitives/checkbox';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/primitives/select';
import type { AllowAlwaysDuration, AllowAlwaysScope } from '@/lib/approval/allowAlwaysScope';
import { isMultilineValue } from '@/lib/approval/editedArgs';
import { deriveCommandPattern } from '@/lib/approval/shellCommandDisplay';

// A multi-line box grows with its text between these rows: too short hides most of a script, too tall lets one
// field fill the card.
const MULTILINE_MIN_ROWS = 3;
const MULTILINE_MAX_ROWS = 12;

interface EditModeViewProps {
  editedArgs: Record<string, string>;
  setEditedArgs: (args: Record<string, string>) => void;
  inputEntries: Array<[string, unknown]>;
  isSingleStringParam: boolean;
  editValidationErrors: string[];
  allowAlwaysInEdit: boolean;
  setAllowAlwaysInEdit: (checked: boolean) => void;
  allowAlwaysScopeInEdit: AllowAlwaysScope;
  setAllowAlwaysScopeInEdit: (scope: AllowAlwaysScope) => void;
  allowAlwaysDurationInEdit?: AllowAlwaysDuration;
  setAllowAlwaysDurationInEdit?: (duration: AllowAlwaysDuration) => void;
  permissionTypeLabel: string;
  toolName: string;
  shellCommand?: string;
  requestId: string;
  onConfirm: () => void;
  onCancel: () => void;
  isLoading: boolean;
  /** The approval timed out while the view was open; its surface owns the countdown (absent: it has none). */
  isExpired?: boolean;
  hideAllowAlways?: boolean;
}

export default function EditModeView({
  editedArgs,
  setEditedArgs,
  inputEntries,
  isSingleStringParam,
  editValidationErrors,
  allowAlwaysInEdit,
  setAllowAlwaysInEdit,
  allowAlwaysScopeInEdit,
  setAllowAlwaysScopeInEdit,
  allowAlwaysDurationInEdit = 'session',
  setAllowAlwaysDurationInEdit,
  permissionTypeLabel,
  toolName,
  shellCommand = '',
  requestId,
  onConfirm,
  onCancel,
  isLoading,
  isExpired = false,
  hideAllowAlways = false,
}: EditModeViewProps) {
  const t = useTranslations('toolApproval');
  // Decided by the text a key starts with, not the text now in its box: deleting the last line break must not swap
  // the box for a one-line one under the person's cursor.
  const multilineKeys = useMemo(
    () => new Set(inputEntries.filter(([, value]) => isMultilineValue(value)).map(([key]) => key)),
    [inputEntries],
  );
  const setText = (key: string, text: string) => setEditedArgs({ ...editedArgs, [key]: text });
  const effectiveShellCommand = useMemo(() => {
    if (isSingleStringParam && inputEntries[0]) {
      const edited = editedArgs[inputEntries[0][0]];
      if (typeof edited === 'string' && edited.trim()) {
        return edited;
      }
    }
    return shellCommand;
  }, [editedArgs, inputEntries, isSingleStringParam, shellCommand]);
  const patternPreview = useMemo(
    () => (effectiveShellCommand ? deriveCommandPattern(effectiveShellCommand) : null),
    [effectiveShellCommand],
  );
  const patternConfirmBlocked =
    allowAlwaysInEdit &&
    allowAlwaysScopeInEdit === 'pattern' &&
    effectiveShellCommand.trim().length > 0 &&
    patternPreview === null;

  return (
    <div className="space-y-3 rounded-lg border p-4">
      <div className="flex items-center gap-2 text-sm font-medium">
        <Pencil className="h-4 w-4 text-blue-500" />
        {t('editTitle')}
      </div>
      <div className="space-y-2">
        {isSingleStringParam ? (
          <Textarea
            value={editedArgs[inputEntries[0][0]] ?? ''}
            onChange={(e) => setText(inputEntries[0][0], e.target.value)}
            className="font-mono text-xs min-h-[80px]"
            // oxlint-disable-next-line jsx-a11y/no-autofocus -- focus follows the user action that revealed this field
            autoFocus
          />
        ) : (
          inputEntries.map(([key]) => {
            const text = editedArgs[key] ?? '';
            const refused = editValidationErrors.includes(key) ? 'border-destructive' : '';
            return (
              <div key={key} className="space-y-1">
                <Label className="text-xs font-mono">{key}</Label>
                {multilineKeys.has(key) ? (
                  <Textarea
                    value={text}
                    onChange={(e) => setText(key, e.target.value)}
                    rows={Math.min(MULTILINE_MAX_ROWS, Math.max(MULTILINE_MIN_ROWS, text.split('\n').length))}
                    className={`font-mono text-xs min-h-[80px] ${refused}`}
                  />
                ) : (
                  <Input
                    value={text}
                    onChange={(e) => setText(key, e.target.value)}
                    className={`font-mono text-xs ${refused}`}
                  />
                )}
              </div>
            );
          })
        )}
      </div>
      {!hideAllowAlways && (
        <div className="space-y-2">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Checkbox
              id={`allow-always-${requestId}`}
              checked={allowAlwaysInEdit}
              onCheckedChange={(checked) => setAllowAlwaysInEdit(!!checked)}
            />
            <Label htmlFor={`allow-always-${requestId}`} className="cursor-pointer text-amber-600 hover:text-amber-700">
              {t('allowAlwaysAfterEdit')}
            </Label>
          </div>

          {allowAlwaysInEdit && (
            <div className="ml-6 space-y-1">
              <Select
                value={allowAlwaysScopeInEdit}
                onValueChange={(v) => setAllowAlwaysScopeInEdit(v as AllowAlwaysScope)}
              >
                <SelectTrigger className="h-8 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="exact">{t('allowAlwaysConfirm.scopeExact')}</SelectItem>
                  <SelectItem value="pattern">{t('allowAlwaysConfirm.scopePattern')}</SelectItem>
                  <SelectItem value="tool">{t('allowAlwaysConfirm.scopeTool')}</SelectItem>
                  <SelectItem value="permission">{t('allowAlwaysConfirm.scopePermission')}</SelectItem>
                </SelectContent>
              </Select>
              <p className="text-[10px] text-muted-foreground">
                {allowAlwaysScopeInEdit === 'permission' &&
                  t('allowAlwaysConfirm.scopePermissionDesc', {
                    permissionType: permissionTypeLabel,
                  })}
                {allowAlwaysScopeInEdit === 'tool' && t('allowAlwaysConfirm.scopeToolDesc', { toolName })}
                {allowAlwaysScopeInEdit === 'exact' && t('allowAlwaysConfirm.scopeExactDesc')}
                {allowAlwaysScopeInEdit === 'pattern' && t('allowAlwaysConfirm.scopePatternDesc')}
              </p>
              {allowAlwaysScopeInEdit === 'pattern' && effectiveShellCommand && (
                <p className="text-[10px]">
                  {patternPreview ? (
                    <span className="font-mono text-foreground/80">
                      {t('allowAlwaysConfirm.scopePatternPreview', { pattern: patternPreview })}
                    </span>
                  ) : (
                    <span className="text-destructive-text">{t('allowAlwaysConfirm.scopePatternUnavailable')}</span>
                  )}
                </p>
              )}

              {setAllowAlwaysDurationInEdit && (
                <div className="pt-2 border-t border-border/40 space-y-1">
                  <Select
                    value={allowAlwaysDurationInEdit}
                    onValueChange={(v) => setAllowAlwaysDurationInEdit(v as AllowAlwaysDuration)}
                  >
                    <SelectTrigger className="h-8 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="session">{t('allowAlwaysConfirm.durationSession')}</SelectItem>
                      <SelectItem value="15m">{t('allowAlwaysConfirm.duration15m')}</SelectItem>
                      <SelectItem value="1h">{t('allowAlwaysConfirm.duration1h')}</SelectItem>
                      <SelectItem value="permanent">{t('allowAlwaysConfirm.durationPermanent')}</SelectItem>
                    </SelectContent>
                  </Select>
                  <p className="text-[10px] text-muted-foreground">
                    {allowAlwaysDurationInEdit === 'session' && t('allowAlwaysConfirm.durationSessionDesc')}
                    {allowAlwaysDurationInEdit === '15m' && t('allowAlwaysConfirm.duration15mDesc')}
                    {allowAlwaysDurationInEdit === '1h' && t('allowAlwaysConfirm.duration1hDesc')}
                    {allowAlwaysDurationInEdit === 'permanent' && t('allowAlwaysConfirm.durationPermanentDesc')}
                  </p>
                </div>
              )}
            </div>
          )}
        </div>
      )}
      {isExpired && <p className="text-xs font-medium text-destructive-text">{t('expired')}</p>}
      <div className="flex gap-2">
        <Button size="sm" onClick={onConfirm} disabled={isLoading || isExpired || patternConfirmBlocked}>
          {t('confirmEdit')}
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel} disabled={isLoading}>
          {t('cancel')}
        </Button>
      </div>
    </div>
  );
}
