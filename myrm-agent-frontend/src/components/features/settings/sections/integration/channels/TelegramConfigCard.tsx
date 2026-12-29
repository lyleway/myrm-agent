'use client';

import { useCallback, useMemo, useState } from 'react';
import { useTranslations } from 'use-intl';
import {
  IconEye,
  IconEyeOff,
  IconLoader,
  IconPlus,
  IconTrash,
  IconWifi,
} from '@/components/features/icons/PremiumIcons';
import { Button } from '@/components/primitives/button';
import { Input } from '@/components/primitives/input';
import { Label } from '@/components/primitives/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/primitives/select';
import { Switch } from '@/components/primitives/switch';
import { isSandbox } from '@/lib/deploy-mode';
import { isProxyUrlInvalid } from '@/lib/proxy-url';
import type { BotCommand, TelegramCredentials } from '@/services/channels';
import { getTelegramCredentials, saveTelegramCredentials, testTelegramConnection } from '@/services/channels';
import { ConnectionBadge } from './ConnectionBadge';
import { CpInboundUrlBanner } from './CpInboundUrlBanner';
import { useChannelConfig } from './useChannelConfig';

const EMPTY_CREDS: TelegramCredentials = {
  botToken: '',
  commands: [],
  webhookUrl: '',
  proxy: '',
  botPolicy: 'deny',
  autoTopic: false,
  notificationsMode: 'important',
  guestMode: false,
};
const CMD_PATTERN = /^[a-z0-9_]{1,32}$/;

function validateCommand(cmd: BotCommand): { command?: string; description?: string } {
  const errors: { command?: string; description?: string } = {};
  if (cmd.command && !CMD_PATTERN.test(cmd.command)) {
    errors.command = 'telegramCommandFormatError';
  }
  if (cmd.command && !cmd.description.trim()) {
    errors.description = 'telegramCommandDescRequired';
  }
  return errors;
}

export function TelegramConfigCard() {
  const t = useTranslations('channels');
  const sandbox = isSandbox();
  const [showToken, setShowToken] = useState(false);

  const { creds, dirty, loading, saving, testing, connStatus, statusLabel, handleChange, handleSave, handleTest } =
    useChannelConfig<TelegramCredentials>({
      emptyCreds: EMPTY_CREDS,
      requiredFields: ['botToken'],
      getCreds: getTelegramCredentials,
      saveCreds: saveTelegramCredentials,
      testConnection: (c) => testTelegramConnection(c.botToken, c.proxy),
      i18nPrefix: 'telegram',
    });

  const credCommands = creds.commands;
  const commands = useMemo(() => credCommands ?? [], [credCommands]);

  const commandErrors = useMemo(() => commands.map(validateCommand), [commands]);

  const hasCommandErrors = useMemo(() => commandErrors.some((e) => e.command || e.description), [commandErrors]);
  const proxyInvalid = !sandbox && isProxyUrlInvalid(creds.proxy);

  const addCommand = useCallback(() => {
    handleChange('commands', [...commands, { command: '', description: '' }]);
  }, [commands, handleChange]);

  const removeCommand = useCallback(
    (index: number) => {
      handleChange(
        'commands',
        commands.filter((_, i) => i !== index),
      );
    },
    [commands, handleChange],
  );

  const updateCommand = useCallback(
    (index: number, field: keyof BotCommand, value: string) => {
      const updated = commands.map((cmd, i) => (i === index ? { ...cmd, [field]: value } : cmd));
      handleChange('commands', updated);
    },
    [commands, handleChange],
  );

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-4 text-sm text-muted-foreground">
        <IconLoader className="h-4 w-4 animate-spin" />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <ConnectionBadge status={connStatus} label={statusLabel} />

      <div className="space-y-2">
        <Label htmlFor="telegram-bot-token">{t('telegramBotToken')}</Label>
        <div className="relative">
          <Input
            id="telegram-bot-token"
            type={showToken ? 'text' : 'password'}
            placeholder="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
            value={creds.botToken}
            onChange={(e) => handleChange('botToken', e.target.value)}
            className="pr-10"
          />
          <button
            type="button"
            className="absolute inset-y-0 right-0 flex items-center pr-3 text-muted-foreground hover:text-foreground"
            onClick={() => setShowToken(!showToken)}
          >
            {showToken ? <IconEyeOff className="h-4 w-4" /> : <IconEye className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {sandbox ? (
        <CpInboundUrlBanner channel="telegram" />
      ) : (
        <div className="space-y-2">
          <Label htmlFor="telegram-webhook-url">{t('telegramWebhookUrl')}</Label>
          <Input
            id="telegram-webhook-url"
            type="url"
            placeholder="https://your-domain.com/channels/telegram/webhook"
            value={creds.webhookUrl ?? ''}
            onChange={(e) => handleChange('webhookUrl', e.target.value)}
          />
          <p className="text-xs text-muted-foreground">{t('telegramWebhookHint')}</p>
          {creds.webhookUrl && !creds.webhookUrl.startsWith('https://') && (
            <p className="text-xs text-destructive-text">{t('telegramWebhookHttpsRequired')}</p>
          )}
        </div>
      )}

      {!sandbox && (
        <div className="space-y-2">
          <Label htmlFor="telegram-proxy">{t('telegramProxy')}</Label>
          <Input
            id="telegram-proxy"
            placeholder="http://127.0.0.1:7890"
            value={creds.proxy ?? ''}
            onChange={(e) => handleChange('proxy', e.target.value)}
          />
          <p className="text-xs text-muted-foreground">{t('telegramProxyHint')}</p>
          {proxyInvalid && <p className="text-xs text-destructive-text">{t('telegramProxyInvalid')}</p>}
        </div>
      )}

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label>{t('telegramBotCommands')}</Label>
          <Button variant="ghost" size="sm" onClick={addCommand} className="h-7 gap-1 px-2 text-xs">
            <IconPlus className="h-3 w-3" />
            {t('telegramAddCommand')}
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">{t('telegramCommandsHint')}</p>
        {commands.map((cmd, i) => {
          const err = commandErrors[i];
          const errKey = err?.command || err?.description;
          return (
            <div key={i} className="space-y-1">
              <div className="flex items-center gap-2">
                <Input
                  placeholder="/start"
                  value={cmd.command}
                  onChange={(e) => updateCommand(i, 'command', e.target.value)}
                  className={`w-32 font-mono text-sm ${err?.command ? 'border-destructive' : ''}`}
                />
                <Input
                  placeholder={t('telegramCommandDescPlaceholder')}
                  value={cmd.description}
                  onChange={(e) => updateCommand(i, 'description', e.target.value)}
                  className={`flex-1 text-sm ${err?.description ? 'border-destructive' : ''}`}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => removeCommand(i)}
                  className="h-8 w-8 shrink-0 p-0 text-muted-foreground hover:text-destructive-text"
                >
                  <IconTrash className="h-3.5 w-3.5" />
                </Button>
              </div>
              {errKey && <p className="text-xs text-destructive-text pl-1">{t(errKey)}</p>}
            </div>
          );
        })}
      </div>

      <div className="space-y-2">
        <Label>{t('feishuBotPolicy')}</Label>
        <Select
          value={creds.botPolicy}
          onValueChange={(v: 'deny' | 'mention_only' | 'allow') => handleChange('botPolicy', v)}
        >
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="deny">{t('feishuBotPolicyDeny')}</SelectItem>
            <SelectItem value="mention_only">{t('feishuBotPolicyMentionOnly')}</SelectItem>
            <SelectItem value="allow">{t('feishuBotPolicyAllow')}</SelectItem>
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">{t('feishuBotPolicyHint')}</p>
      </div>

      <div className="flex items-center justify-between rounded-lg border p-3">
        <div className="space-y-0.5">
          <Label htmlFor="telegram-auto-topic">{t('telegramAutoTopic')}</Label>
          <p className="text-xs text-muted-foreground">{t('telegramAutoTopicHint')}</p>
        </div>
        <Switch
          id="telegram-auto-topic"
          checked={creds.autoTopic ?? false}
          onCheckedChange={(v) => handleChange('autoTopic', v)}
        />
      </div>

      <div className="space-y-2">
        <Label>{t('telegramNotificationsMode')}</Label>
        <Select
          value={creds.notificationsMode ?? 'important'}
          onValueChange={(v: 'important' | 'all') => handleChange('notificationsMode', v)}
        >
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="important">{t('telegramNotificationsImportant')}</SelectItem>
            <SelectItem value="all">{t('telegramNotificationsAll')}</SelectItem>
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">{t('telegramNotificationsHint')}</p>
      </div>

      <div className="flex items-center justify-between rounded-lg border p-3">
        <div className="space-y-0.5">
          <Label htmlFor="telegram-guest-mode">{t('telegramGuestMode')}</Label>
          <p className="text-xs text-muted-foreground">{t('telegramGuestModeHint')}</p>
        </div>
        <Switch
          id="telegram-guest-mode"
          checked={creds.guestMode ?? false}
          onCheckedChange={(v) => handleChange('guestMode', v)}
        />
      </div>

      <div className="flex items-center gap-3 pt-2">
        <Button onClick={handleSave} disabled={saving || hasCommandErrors || proxyInvalid || !dirty} size="sm">
          {saving && <IconLoader className="mr-2 h-3.5 w-3.5 animate-spin" />}
          {t('telegramSave')}
        </Button>
        <Button variant="outline" onClick={handleTest} disabled={testing || !creds.botToken || proxyInvalid} size="sm">
          {testing ? (
            <IconLoader className="mr-2 h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconWifi className="mr-2 h-3.5 w-3.5" />
          )}
          {t('telegramTestConnection')}
        </Button>
      </div>
    </div>
  );
}
