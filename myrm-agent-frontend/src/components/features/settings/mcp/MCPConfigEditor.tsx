import {
  IconCheck,
  IconLoader,
  IconPencil,
  IconPlus,
  IconShield,
  IconX,
} from '@/components/features/icons/PremiumIcons';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils/classnameUtils';
import { getMcpFindingDescription, getMcpFindingRecommendation } from '@/lib/utils/mcp-config';
import { Switch } from '@/components/primitives/switch';
import { InputField } from '../FormFields';
import { MCPServiceConfig } from '@/store/useConfigStore';
import { PendingDescriptionChoice } from '@/hooks/settings/useMCPConfig';
import type { MCPScanFinding } from '@/store/config/types';
import JsonEditor from '../JsonEditor';
import OptionSelect from '../OptionSelect';
import { MCPDescriptionChoiceDialog } from './MCPDescriptionChoiceDialog';
import { MCPHeadersSection } from './MCPHeadersSection';
import { MCPOAuthSection } from './MCPOAuthSection';
import { MCPTlsSection } from './MCPTlsSection';

interface MCPConfigEditorProps {
  show: boolean;
  editingIndex: number | null;
  formData: MCPServiceConfig;
  rawArgsInput: string;
  errors: Record<string, string>;
  isValidating: boolean;
  validationSuccess: boolean;
  validationError: string;
  validationLatency: number | null;
  scanFindings: MCPScanFinding[];
  isLiveScanning: boolean;
  connectionTypeOptions: Array<{ value: string; label: string; description: string }>;
  pendingDescriptionChoice: PendingDescriptionChoice | null;
  onFormDataChange: (data: MCPServiceConfig) => void;
  onRawArgsInputChange: (value: string) => void;
  onSave: () => void;
  onCancel: () => void;
  onConfirmDescription: (desc: string) => void;
  onCancelDescriptionChoice: () => void;
}

/**
 * MCP 配置编辑弹窗
 *
 * 验证通过后若 MCP 返回了 instructions 且与用户填写的描述不同，
 * 会弹出 MCPDescriptionChoiceDialog 让用户二选一。
 */
export function MCPConfigEditor({
  show,
  editingIndex,
  formData,
  rawArgsInput,
  errors,
  isValidating,
  validationSuccess,
  validationError,
  validationLatency,
  scanFindings,
  isLiveScanning,
  connectionTypeOptions,
  pendingDescriptionChoice,
  onFormDataChange,
  onRawArgsInputChange,
  onSave,
  onCancel,
  onConfirmDescription,
  onCancelDescriptionChoice,
}: MCPConfigEditorProps) {
  const t = useTranslations('settings');

  if (!show) {
    return null;
  }

  return (
    <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4">
      <div className="bg-white dark:bg-background rounded-2xl max-w-2xl w-full mx-4 shadow-xl overflow-hidden max-h-[90vh] flex flex-col">
        {/* 弹窗头部 */}
        <div className="flex items-center justify-between p-5 border-b border-border shrink-0">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-lg bg-primary/10">
              {editingIndex !== null ? (
                <IconPencil className="w-[18px] h-[18px] text-primary" />
              ) : (
                <IconPlus className="w-[18px] h-[18px] text-primary" />
              )}
            </div>
            <h3 className="text-lg font-semibold text-foreground">
              {editingIndex !== null ? t('mcpEditService') : t('mcpAddService')}
            </h3>
          </div>
          <button onClick={onCancel} className="p-2 rounded-lg hover:bg-muted transition-colors">
            <IconX className="w-[18px] h-[18px] text-muted-foreground" />
          </button>
        </div>

        {/* 弹窗内容 - 可滚动 */}
        <div className="p-5 space-y-4 overflow-y-auto flex-1">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <InputField
              label={t('mcpServiceName')}
              value={formData.name}
              onChange={(e) => onFormDataChange({ ...formData, name: e.target.value })}
              error={errors.name}
              placeholder={t('mcpServiceNamePlaceholder')}
            />

            <div className="flex flex-col space-y-1">
              <label className="text-black/70 dark:text-white/70 text-sm">{t('mcpConnectionType')}</label>
              <OptionSelect
                value={formData.type}
                onChange={(value) => {
                  const nextType = value as 'sse' | 'stdio' | 'streamable_http';
                  onFormDataChange({
                    ...formData,
                    type: nextType,
                    keepaliveInterval: nextType === 'stdio' ? null : (formData.keepaliveInterval ?? null),
                  });
                }}
                options={connectionTypeOptions}
              />
            </div>
          </div>

          {(formData.type === 'sse' || formData.type === 'streamable_http') && (
            <InputField
              label="URL"
              value={formData.url || ''}
              onChange={(e) => onFormDataChange({ ...formData, url: e.target.value })}
              error={errors.url}
              placeholder={t('mcpUrlPlaceholder')}
            />
          )}

          {formData.type === 'stdio' && (
            <>
              <InputField
                label={t('mcpCommand')}
                value={formData.command || ''}
                onChange={(e) => onFormDataChange({ ...formData, command: e.target.value })}
                error={errors.command}
                placeholder={t('mcpCommandPlaceholder')}
              />

              <div className="flex flex-col space-y-2">
                <label className="text-black/70 dark:text-white/70 text-sm">{t('mcpArgs')}</label>
                <div className="text-xs text-black/60 dark:text-white/60 space-y-1">
                  <p>{t('mcpArgsHint')}</p>
                </div>
                <textarea
                  value={rawArgsInput}
                  onChange={(e) => onRawArgsInputChange(e.target.value)}
                  className={cn(
                    'w-full px-3 py-2 border border-border rounded-lg text-sm resize-none font-mono',
                    'bg-muted/30 focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary/50',
                  )}
                  rows={4}
                  placeholder={`["-y", "mcp-server-example"]`}
                />
                {/* 参数预览 */}
                {rawArgsInput.trim() && (
                  <div className="p-2 bg-muted/50 rounded-lg border border-border">
                    <p className="text-xs text-black/60 dark:text-white/60 mb-1">{t('mcpArgsPreview')}</p>
                    <div className="text-xs font-mono text-black/80 dark:text-white/80">
                      {(() => {
                        try {
                          const trimmedInput = rawArgsInput.trim();
                          let previewArgs: string[] = [];

                          if (trimmedInput.startsWith('[') && trimmedInput.endsWith(']')) {
                            const parsedArgs = JSON.parse(trimmedInput);
                            if (Array.isArray(parsedArgs)) {
                              previewArgs = parsedArgs.map((arg) => String(arg)).filter((arg) => arg.trim() !== '');
                            } else {
                              return <span className="text-red-500">{t('mcpArgsErrorNotArray')}</span>;
                            }
                          } else {
                            previewArgs = rawArgsInput.split('\n').filter((arg) => arg.trim() !== '');
                          }

                          return (
                            <span className="text-green-600 dark:text-green-400">
                              [{previewArgs.map((arg) => `"${arg}"`).join(', ')}]
                            </span>
                          );
                        } catch (error) {
                          return (
                            <span className="text-red-500">
                              {t('mcpArgsErrorParse')}: {error instanceof Error ? error.message : ''}
                            </span>
                          );
                        }
                      })()}
                    </div>
                  </div>
                )}
              </div>
            </>
          )}

          <InputField
            label={t('mcpDescription')}
            value={formData.description}
            onChange={(e) => onFormDataChange({ ...formData, description: e.target.value })}
            error={errors.description}
            placeholder={t('mcpDescriptionPlaceholder')}
          />

          {/* 额外参数配置 */}
          <div className="w-full overflow-x-auto">
            <JsonEditor
              label={t('mcpExtraParams')}
              value={formData.extra_params || {}}
              onChange={(value) => onFormDataChange({ ...formData, extra_params: value })}
              tooltip={t('mcpExtraParamsTooltip')}
              placeholder={`{\n  "env": {\n    "KEY": "VALUE"\n  },\n  "cwd": "/path/to/working/directory"\n}`}
            />
          </div>

          {/* 超时配置 */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <InputField
              label={t('mcpConnectTimeout')}
              type="number"
              value={formData.connectTimeout ?? ''}
              onChange={(e) =>
                onFormDataChange({
                  ...formData,
                  connectTimeout: e.target.value ? Number(e.target.value) : null,
                })
              }
              placeholder="15"
            />
            <InputField
              label={t('mcpExecuteTimeout')}
              type="number"
              value={formData.executeTimeout ?? ''}
              onChange={(e) =>
                onFormDataChange({
                  ...formData,
                  executeTimeout: e.target.value ? Number(e.target.value) : null,
                })
              }
              placeholder="120"
            />
            {(formData.type === 'sse' || formData.type === 'streamable_http') && (
              <InputField
                label={t('mcpKeepaliveInterval')}
                type="number"
                value={formData.keepaliveInterval ?? ''}
                error={errors.keepaliveInterval}
                onChange={(e) =>
                  onFormDataChange({
                    ...formData,
                    keepaliveInterval: e.target.value ? Number(e.target.value) : null,
                  })
                }
                placeholder="180"
              />
            )}
          </div>

          {/* Result cache policy (advanced) */}
          <div className="rounded-lg border border-border p-3 space-y-3">
            <div className="space-y-1">
              <p className="text-sm font-medium text-foreground">{t('mcpCacheTitle')}</p>
              <p className="text-xs text-muted-foreground">{t('mcpCacheHint')}</p>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <InputField
                label={t('mcpCacheTtlSeconds')}
                type="number"
                value={formData.cacheTtlSeconds ?? ''}
                error={errors.cacheTtlSeconds}
                onChange={(e) =>
                  onFormDataChange({
                    ...formData,
                    cacheTtlSeconds: e.target.value ? Number(e.target.value) : null,
                  })
                }
                placeholder={t('mcpCacheTtlPlaceholder')}
              />
              <InputField
                label={t('mcpCacheableTools')}
                value={(formData.cacheableTools ?? []).join(', ')}
                onChange={(e) =>
                  onFormDataChange({
                    ...formData,
                    cacheableTools: e.target.value ? e.target.value.split(',').map((name) => name.trim()) : null,
                  })
                }
                placeholder={t('mcpCacheableToolsPlaceholder')}
              />
            </div>
          </div>

          {/* HTTP Headers (HTTP transports only) */}
          {(formData.type === 'sse' || formData.type === 'streamable_http') && (
            <MCPHeadersSection formData={formData} onFormDataChange={onFormDataChange} />
          )}

          {/* TLS / mTLS (HTTP transports only) */}
          {(formData.type === 'sse' || formData.type === 'streamable_http') && (
            <MCPTlsSection formData={formData} onFormDataChange={onFormDataChange} />
          )}

          {/* OAuth 2.0 (HTTP transports only) */}
          {(formData.type === 'sse' || formData.type === 'streamable_http') && (
            <MCPOAuthSection formData={formData} onFormDataChange={onFormDataChange} />
          )}

          <div className="flex items-start justify-between gap-3 rounded-lg border border-border p-3">
            <div className="space-y-1">
              <p className="text-sm font-medium text-foreground">{t('mcpStateAwareSerialMode')}</p>
              <p className="text-xs text-muted-foreground">{t('mcpStateAwareSerialModeHint')}</p>
            </div>
            <Switch
              checked={Boolean(formData.hostSerial)}
              onCheckedChange={(checked) => onFormDataChange({ ...formData, hostSerial: checked })}
            />
          </div>

          <div className="flex items-center space-x-3">
            <Switch
              checked={formData.enabled}
              onCheckedChange={(checked) => onFormDataChange({ ...formData, enabled: checked })}
            />
            <span className="text-sm text-black/70 dark:text-white/70">{t('mcpEnableService')}</span>
          </div>

          {(isLiveScanning || scanFindings.length > 0) && (
            <div className="p-3 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg space-y-2">
              <p className="text-sm font-medium text-amber-800 dark:text-amber-300 flex items-center gap-2">
                {isLiveScanning ? <IconLoader className="w-4 h-4 animate-spin" /> : <IconShield className="w-4 h-4" />}
                {isLiveScanning ? t('mcpScanRunning') : t('mcpScanFindingsTitle')}
              </p>
              {!isLiveScanning && (
                <ul className="text-xs text-amber-700 dark:text-amber-400 space-y-2">
                  {scanFindings.slice(0, 5).map((finding, idx) => (
                    <li key={`${finding.field}-${idx}`} className="space-y-0.5">
                      <div>
                        [{finding.severity}] {getMcpFindingDescription(finding, t)}
                      </div>
                      {finding.recommendation ? (
                        <div className="text-muted-foreground">{getMcpFindingRecommendation(finding, t)}</div>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {validationError && (
            <div className="p-3 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-lg">
              <p className="text-sm text-red-600 dark:text-red-400">{validationError}</p>
            </div>
          )}
        </div>

        {/* 弹窗底部 */}
        <div className="flex justify-end gap-3 p-5 border-t border-border bg-muted/20 shrink-0">
          <button
            onClick={onCancel}
            className="px-4 py-2 text-sm text-muted-foreground hover:bg-muted rounded-lg transition-colors"
          >
            {t('mcpCancel')}
          </button>
          <button
            onClick={onSave}
            disabled={isValidating}
            className={cn(
              'flex items-center space-x-2 px-4 py-2 rounded-lg text-sm font-medium transition-colors',
              validationSuccess ? 'bg-green-500 text-white' : 'bg-primary text-white hover:bg-primary/90',
              isValidating && 'opacity-50 cursor-not-allowed',
            )}
          >
            {isValidating ? (
              <IconLoader className="w-4 h-4 animate-spin" />
            ) : validationSuccess ? (
              <IconCheck className="w-4 h-4" />
            ) : null}
            <span>
              {isValidating
                ? t('mcpValidating')
                : validationSuccess
                  ? `${t('mcpSaveSuccess')}${validationLatency ? ` (${validationLatency}ms)` : ''}`
                  : t('mcpSaveConfig')}
            </span>
          </button>
        </div>
      </div>

      {/* 描述选择对话框 */}
      {pendingDescriptionChoice && (
        <MCPDescriptionChoiceDialog
          userDescription={pendingDescriptionChoice.finalFormData.description}
          serverInstructions={pendingDescriptionChoice.serverInstructions}
          onConfirm={onConfirmDescription}
          onCancel={onCancelDescriptionChoice}
        />
      )}
    </div>
  );
}
