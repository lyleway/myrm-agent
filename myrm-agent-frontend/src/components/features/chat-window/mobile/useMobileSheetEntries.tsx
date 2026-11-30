/**
 * [INPUT]
 * - @/store/useChatStore (POS: 聊天状态总线)
 * - @/store/useProviderStore (POS: 模型与 Provider 注册表)
 * - @/lib/model-binding (POS: 模型选择解析)
 * - @/store/useFeatureGateStore (POS: 功能门控状态)
 * - @/services/i18nToastService::showI18nToast (POS: 分支创建结果的 i18n toast)
 * - ThinkingIntensityButton::useGlobalIntensity (POS: 思考强度选择器及其响应式全局状态)
 *
 * [OUTPUT]
 * - useMobileSheetEntries: 为 MobileActionSheet 构建 entries 数据的 hook。
 *
 * [POS]
 * 移动端 ActionSheet 数据构建层。将分散在各独立组件中的功能入口聚合为统一的列表数据结构。
 */
'use client';

import { useMemo, useCallback } from 'react';
import { Brain, GitFork, Sparkles, Target, BookOpen } from 'lucide-react';
import { useTranslations } from 'next-intl';
import useChatStore from '@/store/useChatStore';
import useProviderStore from '@/store/useProviderStore';
import { useShallow } from 'zustand/react/shallow';
import { resolveActiveModelSelection } from '@/lib/model-binding';
import { showI18nToast } from '@/services/i18nToastService';
import { useFeatureGateStore } from '@/store/useFeatureGateStore';
import {
  INTENSITY_OPTIONS,
  type IntensityLevel,
  setGlobalIntensity,
  useGlobalIntensity,
} from '@/components/features/message-input-actions/ThinkingIntensityButton';
import type { MobileActionSheetEntry, MobileActionSheetOption } from './MobileActionSheet';

interface UseMobileSheetEntriesOptions {
  onClose: () => void;
}

export function useMobileSheetEntries({ onClose }: UseMobileSheetEntriesOptions): MobileActionSheetEntry[] {
  const t = useTranslations('common');
  const thinkT = useTranslations('thinkingIntensity');
  const tKnowledge = useTranslations('chat.knowledgePicker');

  const {
    agentConfig,
    actionMode,
    updateAgentConfig,
    isGoalMode,
    setIsGoalMode,
    chatId,
    messages,
    loading,
    activeKnowledgeBaseIds,
  } = useChatStore(
    useShallow((s) => ({
      agentConfig: s.agentConfig,
      actionMode: s.actionMode,
      updateAgentConfig: s.updateAgentConfig,
      isGoalMode: s.isGoalMode,
      setIsGoalMode: s.setIsGoalMode,
      chatId: s.chatId,
      messages: s.messages,
      loading: s.loading,
      activeKnowledgeBaseIds: s.activeKnowledgeBaseIds,
    })),
  );

  const { providers, defaultModelConfig, getEnabledModels } = useProviderStore(
    useShallow((s) => ({
      providers: s.providers,
      defaultModelConfig: s.defaultModelConfig,
      getEnabledModels: s.getEnabledModels,
    })),
  );

  const isGoalsEnabled = useFeatureGateStore((s) => s.isEnabled('goals_system'));

  const currentSelection = useMemo(
    () => resolveActiveModelSelection(actionMode, agentConfig, defaultModelConfig, providers),
    [actionMode, agentConfig, defaultModelConfig, providers],
  );

  const enabledModels = useMemo(() => getEnabledModels(), [getEnabledModels]);

  const handleModelSelect = useCallback(
    (key: string) => {
      const [providerId, model] = key.split('::');
      if (!providerId || !model || !agentConfig) {
        return;
      }
      updateAgentConfig({ modelSelection: { providerId, model } });
    },
    [agentConfig, updateAgentConfig],
  );

  const handleGoalToggle = useCallback(() => {
    setIsGoalMode(!isGoalMode);
    onClose();
  }, [isGoalMode, setIsGoalMode, onClose]);

  const handleFork = useCallback(async () => {
    if (!chatId || messages.length === 0 || loading) {
      return;
    }
    onClose();
    try {
      const [{ forkConversation }, { default: workspaceStore }] = await Promise.all([
        import('@/services/fork-api'),
        import('@/store/useWorkspaceStore'),
      ]);
      const response = await forkConversation(chatId, messages.length - 1);
      if (response.success && response.data.new_chat_id) {
        showI18nToast('commands.builtin.forkSuccess', undefined, { type: 'success' });
        workspaceStore.getState().addPane(response.data.new_chat_id);
      } else {
        showI18nToast('commands.builtin.forkFailed', undefined, { type: 'error' });
      }
    } catch (e) {
      console.error('[MobileFork]', e);
      showI18nToast('commands.builtin.forkFailed', undefined, { type: 'error' });
    }
  }, [chatId, messages.length, loading, onClose]);

  const currentModelLabel = currentSelection?.model ?? t('selectModel');

  const modelOptions: MobileActionSheetOption[] = useMemo(
    () =>
      enabledModels.map((m) => ({
        key: `${m.providerId}::${m.model}`,
        label: m.model,
        description: m.providerName,
        active: currentSelection?.providerId === m.providerId && currentSelection?.model === m.model,
      })),
    [enabledModels, currentSelection],
  );

  const { intensity: currentIntensity, customValue } = useGlobalIntensity();
  // A custom value replaces the level, so no listed level is the active one while it is set.
  const currentThinkingLabel = customValue || thinkT(currentIntensity);

  const handleIntensitySelect = useCallback((key: string) => {
    setGlobalIntensity(key as IntensityLevel);
  }, []);

  const intensityOptions: MobileActionSheetOption[] = useMemo(
    () =>
      INTENSITY_OPTIONS.map(({ value, labelKey }) => ({
        key: value,
        label: thinkT(labelKey),
        active: !customValue && currentIntensity === value,
      })),
    [thinkT, currentIntensity, customValue],
  );

  return useMemo(() => {
    const entries: MobileActionSheetEntry[] = [
      {
        key: 'model',
        icon: <Brain size={16} />,
        label: t('model'),
        meta: currentModelLabel,
        submenu: {
          title: t('model'),
          options: modelOptions,
          onSelect: handleModelSelect,
        },
      },
      {
        key: 'thinking',
        icon: <Sparkles size={16} />,
        label: thinkT('title'),
        meta: currentThinkingLabel,
        submenu: {
          title: thinkT('title'),
          options: intensityOptions,
          onSelect: handleIntensitySelect,
        },
      },
    ];

    if (isGoalsEnabled) {
      entries.push({
        key: 'goal',
        icon: <Target size={16} />,
        label: t('goalMode'),
        meta: isGoalMode ? t('enabled') : undefined,
        onClick: handleGoalToggle,
      });
    }

    const mountedCount = activeKnowledgeBaseIds.length;
    entries.push({
      key: 'knowledge',
      icon: <BookOpen size={16} className="text-violet-500" />,
      label: tKnowledge('title'),
      meta: mountedCount > 0 ? tKnowledge('activeCount', { count: mountedCount }) : undefined,
      onClick: () => {
        onClose();
        const toggleBtn = document.querySelector('[data-testid="knowledge-picker-toggle"]') as HTMLButtonElement | null;
        if (toggleBtn) {
          toggleBtn.click();
        }
      },
    });

    if (chatId && messages.length > 0 && !loading) {
      entries.push({
        key: 'fork',
        icon: <GitFork size={16} />,
        label: t('forkBranch'),
        onClick: handleFork,
      });
    }

    return entries;
  }, [
    t,
    thinkT,
    currentModelLabel,
    currentThinkingLabel,
    modelOptions,
    handleModelSelect,
    handleIntensitySelect,
    intensityOptions,
    isGoalsEnabled,
    isGoalMode,
    handleGoalToggle,
    chatId,
    messages.length,
    loading,
    handleFork,
    activeKnowledgeBaseIds.length,
    tKnowledge,
    onClose,
  ]);
}
