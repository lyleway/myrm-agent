'use client';

import { memo, useCallback, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Zap } from 'lucide-react';
import { cn } from '@/lib/utils/classnameUtils';
import { useStoredConfig } from '@/hooks/settings/useStoredConfig';
import useChatStore from '@/store/useChatStore';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/primitives/select';
import ExternalHistoryConsentDialog from './ExternalHistoryConsentDialog';

const OFF = '__off__';

/**
 * 直连外部 Agent 选择器
 *
 * 从外部 agent 配置中读取已启用的 agent 列表，
 * 让用户选择后绕过主 LLM 直接路由到指定外部 agent。
 * 在已经有消息的对话里改选一个 Agent，要先问是否把此前的消息交给它（见 ExternalHistoryConsentDialog）；
 * 关掉直连会同时收回这个同意。
 */
const DirectDelegateSelector = memo(() => {
  const t = useTranslations('agent.configPanel');
  const stored = useStoredConfig('externalAgents');
  // Nothing is offered until the saved agents are known, so a selector opened early is not left hidden for good.
  const agents = useMemo(() => (stored?.agents ?? []).filter((a) => a.enabled), [stored]);
  const agentConfig = useChatStore((state) => state.agentConfig);
  const updateAgentConfig = useChatStore((state) => state.updateAgentConfig);
  const [asked, setAsked] = useState({ agent: '', open: false });

  const selected = agentConfig?.forceExternalAgent || OFF;

  const handleChange = useCallback(
    (value: string) => {
      if (value === OFF) {
        updateAgentConfig({ forceExternalAgent: undefined, externalHistoryConsent: undefined });
        return;
      }
      const { chatId, messages } = useChatStore.getState();
      if (chatId && messages.length > 0) {
        setAsked({ agent: value, open: true });
        return;
      }
      updateAgentConfig({ forceExternalAgent: value });
    },
    [updateAgentConfig],
  );

  const answer = useCallback(
    (agent: string, share: boolean) => {
      const chatId = useChatStore.getState().chatId;
      updateAgentConfig({
        forceExternalAgent: agent,
        externalHistoryConsent: share && chatId ? { chatId, agent } : undefined,
      });
      setAsked((previous) => ({ ...previous, open: false }));
    },
    [updateAgentConfig],
  );
  const cancel = useCallback(() => setAsked((previous) => ({ ...previous, open: false })), []);

  if (agents.length === 0) {
    return null;
  }

  return (
    <div className="flex items-center gap-2 mt-3">
      <Zap size={14} className="text-amber-500 flex-shrink-0" />
      <span className="text-xs text-muted-foreground whitespace-nowrap">{t('directDelegate')}</span>
      <Select value={selected} onValueChange={handleChange}>
        <SelectTrigger
          className={cn(
            'flex-1 min-w-0 h-7 text-xs px-2 rounded-full border-border/50',
            selected !== OFF && 'border-amber-400/50 bg-amber-50/30 dark:bg-amber-950/20',
          )}
        >
          <SelectValue placeholder={t('directDelegateOff')} />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={OFF}>{t('directDelegateOff')}</SelectItem>
          {agents.map((a) => (
            <SelectItem key={a.name} value={a.name}>
              {a.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <ExternalHistoryConsentDialog
        open={asked.open}
        agent={asked.agent}
        onShare={(agent) => answer(agent, true)}
        onKeepSeparate={(agent) => answer(agent, false)}
        onCancel={cancel}
      />
    </div>
  );
});
DirectDelegateSelector.displayName = 'DirectDelegateSelector';

export default DirectDelegateSelector;
