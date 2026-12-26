'use client';

/**
 * [INPUT]
 * - @/store/useChatStore (POS: 当前会话 agentConfig、actionMode、loading 与配置面板开关)
 * - @/store/useAgentStore::useAgentStore (POS: 智能体详情拉取)
 * - @/hooks/agent/useAgentPicker::useAgentPicker (POS: 预置/自定义智能体列表与环境可用性)
 * - ../message-input-actions/AgentIndicatorAvatar (POS: 统一 20px 智能体头像)
 *
 * [OUTPUT]
 * - AgentIdentityChip: 首页居中与会话顶栏左侧共用的唯一一等智能体身份与快切器
 *
 * [POS]
 * 首页与会话顶栏共用的智能体身份与切换入口；切换请求防竞态（仅最后一次选择生效），选中非默认智能体时可一键重置。
 */

import { useCallback, useRef } from 'react';
import { useRouter } from 'next/navigation';
import { useLocale, useTranslations } from 'next-intl';
import { AiNetworkIcon, BotIcon } from 'hugeicons-react';
import { BookOpen, Check, ChevronDown, RotateCcw, Settings, SlidersHorizontal } from 'lucide-react';
import { getBuiltinAgentName } from '@/components/agent/builtin-agent-i18n';
import { findLucideIcon } from '@/components/agent/lucide-icon-resolver';
import { AgentIndicatorAvatar } from '@/components/features/message-input-actions/AgentIndicatorAvatar';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/primitives/dropdown-menu';
import { useAgentPicker } from '@/hooks/agent/useAgentPicker';
import { toast } from '@/hooks/shared/useToast';
import { buildAgentConfig } from '@/lib/utils/agent-config';
import { cn } from '@/lib/utils/classnameUtils';
import type { AgentListItem } from '@/services/agent';
import useAgentStore from '@/store/useAgentStore';
import useChatStore from '@/store/useChatStore';
import type { PresetAgent } from '@/types/presetAgent';
import { useShallow } from 'zustand/react/shallow';

export interface AgentIdentityChipProps {
  variant?: 'hero' | 'header';
  className?: string;
}

export function AgentIdentityChip({ variant = 'header', className }: AgentIdentityChipProps) {
  const t = useTranslations('agent.indicator');
  const locale = useLocale();
  const router = useRouter();
  const latestChoice = useRef(0);

  const { agentConfig, setAgentConfig, actionMode, toggleConfigPanel, loading } = useChatStore(
    useShallow((state) => ({
      agentConfig: state.agentConfig,
      setAgentConfig: state.setAgentConfig,
      actionMode: state.actionMode,
      toggleConfigPanel: state.toggleConfigPanel,
      loading: state.loading,
    })),
  );

  const handleSelectPreset = useCallback(
    async (preset: PresetAgent) => {
      const choice = ++latestChoice.current;
      const fullAgent = await useAgentStore.getState().fetchAgent(preset.id);
      if (choice !== latestChoice.current) {
        return;
      }

      const presetIdentity = { presetId: preset.id, presetName: preset.name, presetIcon: preset.icon };
      setAgentConfig(
        fullAgent
          ? { ...buildAgentConfig(fullAgent), ...presetIdentity }
          : {
              agentId: preset.id,
              selectedSkillIds: preset.skillIds || [],
              skillConfigs: {},
              selectedMcpNames: [],
              systemPrompt: preset.systemPrompt || '',
              useGlobalInstruction: true,
              autoRestoreDomains: [],
              ...presetIdentity,
            },
      );
      toast({ title: t('switchSuccess'), description: preset.name });
    },
    [setAgentConfig, t],
  );

  const handleSelectCustomAgent = useCallback(
    async (agent: AgentListItem) => {
      const choice = ++latestChoice.current;
      const fullAgent = await useAgentStore.getState().fetchAgent(agent.id);
      if (choice !== latestChoice.current) {
        return;
      }

      setAgentConfig(
        fullAgent
          ? buildAgentConfig(fullAgent)
          : {
              agentId: agent.id,
              agentName: agent.name,
              avatarUrl: agent.avatar_url,
              selectedSkillIds: agent.skill_ids ?? [],
              selectedMcpNames: agent.mcp_ids ?? [],
              systemPrompt: '',
              useGlobalInstruction: true,
              skillConfigs: {},
              autoRestoreDomains: [],
            },
      );
      toast({ title: t('switchSuccess'), description: agent.name });
    },
    [setAgentConfig, t],
  );

  const handleResetDefault = useCallback(() => {
    latestChoice.current += 1;
    setAgentConfig(null);
    toast({ title: t('switchSuccess'), description: t('default') });
  }, [setAgentConfig, t]);

  const { presetAgents, customAgents, handlePresetClick, handleCustomAgentClick } = useAgentPicker({
    onSelectPreset: handleSelectPreset,
    onSelectCustomAgent: handleSelectCustomAgent,
  });

  const selectedSkillCount = agentConfig?.selectedSkillIds?.length || 0;
  const selectedMcpCount = agentConfig?.selectedMcpNames?.length || 0;
  const hasCustomInstruction = (agentConfig?.systemPrompt?.trim().length || 0) > 0;
  const totalConfigCount = selectedSkillCount + selectedMcpCount + (hasCustomInstruction ? 1 : 0);
  const hasSelectedAgent = Boolean(
    agentConfig && (agentConfig.agentId || agentConfig.presetId || totalConfigCount > 0),
  );

  if (variant === 'hero' && actionMode !== 'agent') {
    return null;
  }
  if (variant === 'header' && actionMode !== 'agent' && !hasSelectedAgent) {
    return null;
  }

  const resolvedName = hasSelectedAgent
    ? agentConfig?.presetName ||
      (agentConfig?.agentId
        ? getBuiltinAgentName(agentConfig.agentId, agentConfig.agentName || '', locale)
        : agentConfig?.agentName) ||
      t('default')
    : t('default');

  const currentAgentId = agentConfig?.agentId || agentConfig?.presetId;
  const activeAgentId = agentConfig?.agentId;
  const hasWiki = Boolean(activeAgentId && agentConfig?.enabledBuiltinTools?.includes('wiki'));

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild disabled={loading}>
        <button
          type="button"
          data-testid="agent-identity-chip"
          aria-label={t('switchAgent')}
          className={cn(
            'inline-flex min-w-0 items-center gap-2 whitespace-nowrap cursor-pointer transition-colors duration-200 motion-reduce:transition-none',
            variant === 'hero'
              ? 'rounded-full border border-border/70 bg-card px-3 py-1.5 text-xs font-medium text-foreground shadow-2xs hover:border-border hover:bg-muted/40'
              : 'h-8 max-w-[220px] rounded-lg px-2 text-sm font-medium text-foreground hover:bg-muted/60',
            loading && 'opacity-60 cursor-not-allowed',
            className,
          )}
        >
          <span className="flex h-5 w-5 shrink-0 items-center justify-center">
            <AgentIndicatorAvatar agentConfig={agentConfig} hasSelectedAgent={hasSelectedAgent} />
          </span>
          <span className="max-w-[180px] truncate sm:max-w-[220px]">{resolvedName}</span>
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>

      <DropdownMenuContent
        side="bottom"
        align={variant === 'hero' ? 'center' : 'start'}
        sideOffset={6}
        className="w-64 max-h-80 overflow-y-auto p-1.5"
      >
        {hasSelectedAgent && (
          <>
            <DropdownMenuItem
              onClick={handleResetDefault}
              className="flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer text-muted-foreground hover:text-foreground"
            >
              <RotateCcw size={14} className="shrink-0" />
              <span className="truncate">{t('resetDefault')}</span>
            </DropdownMenuItem>
            <DropdownMenuSeparator className="my-1.5" />
          </>
        )}

        {presetAgents.length > 0 && (
          <>
            <DropdownMenuLabel className="text-[11px] font-semibold text-muted-foreground px-2 py-1">
              {t('builtinPresets')}
            </DropdownMenuLabel>
            {presetAgents.map((preset) => {
              const isSelected = currentAgentId === preset.id;
              const IconComp = findLucideIcon(preset.icon) ?? BotIcon;
              return (
                <DropdownMenuItem
                  key={preset.id}
                  onClick={() => handlePresetClick(preset)}
                  className={cn(
                    'flex items-center justify-between gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer',
                    isSelected && 'bg-primary/10 text-primary font-medium',
                  )}
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <div className="w-4 h-4 shrink-0 flex items-center justify-center text-muted-foreground">
                      <IconComp size={14} className={isSelected ? 'text-primary' : ''} />
                    </div>
                    <span className="truncate">{preset.name}</span>
                  </div>
                  {isSelected && <Check size={14} className="text-primary shrink-0" />}
                </DropdownMenuItem>
              );
            })}
          </>
        )}

        {customAgents.length > 0 && (
          <>
            <DropdownMenuSeparator className="my-1.5" />
            <DropdownMenuLabel className="text-[11px] font-semibold text-muted-foreground px-2 py-1">
              {t('customAgents')}
            </DropdownMenuLabel>
            {customAgents.map((agent) => {
              const isSelected = currentAgentId === agent.id;
              return (
                <DropdownMenuItem
                  key={agent.id}
                  onClick={() => handleCustomAgentClick(agent)}
                  className={cn(
                    'flex items-center justify-between gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer',
                    isSelected && 'bg-primary/10 text-primary font-medium',
                  )}
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <div className="w-4 h-4 shrink-0 rounded bg-primary/20 flex items-center justify-center text-[10px]">
                      <AiNetworkIcon size={12} className="text-primary" />
                    </div>
                    <span className="truncate">{agent.name}</span>
                  </div>
                  {isSelected && <Check size={14} className="text-primary shrink-0" />}
                </DropdownMenuItem>
              );
            })}
          </>
        )}

        <DropdownMenuSeparator className="my-1.5" />

        <DropdownMenuItem
          onClick={toggleConfigPanel}
          className="flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer text-muted-foreground hover:text-foreground"
        >
          <SlidersHorizontal size={14} className="shrink-0" />
          <span>{t('openConfigPanel')}</span>
        </DropdownMenuItem>

        {hasWiki && activeAgentId && (
          <DropdownMenuItem
            onClick={() => router.push(`/settings/wiki?agentId=${encodeURIComponent(activeAgentId)}`)}
            className="flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer text-muted-foreground hover:text-foreground"
          >
            <BookOpen size={14} className="shrink-0" />
            <span>{t('wikiSettings')}</span>
          </DropdownMenuItem>
        )}

        <DropdownMenuItem
          onClick={() => router.push('/settings/agents')}
          className="flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer text-muted-foreground hover:text-foreground"
        >
          <Settings size={14} className="shrink-0" />
          <span>{t('manageAgents')}</span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
