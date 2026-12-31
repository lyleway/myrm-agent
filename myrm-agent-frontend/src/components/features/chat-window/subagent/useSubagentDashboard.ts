/**
 * [INPUT]
 * - lib/utils/subagentTree::{buildTree, filterNodes, flattenTree, sortNodes} (POS: 树结构与元数据推导)
 * - store/chat/useSubagentStore / store/useChatStore (POS: 子智能体与主聊天状态)
 * - @/lib/api::fetchWithTimeout (POS: 子智能体控制端点请求)
 *
 * [OUTPUT]
 * - useSubagentDashboard: 子智能体面板的树数据、排序过滤、委托暂停、全部停止与深链打开状态
 *
 * [POS]
 * 把 SubagentDashboard 的状态与副作用从视图组件中拆出，保证面板组件保持纯组合与单文件行数红线。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'use-intl';
import { toast } from 'sonner';
import { fetchWithTimeout } from '@/lib/api';
import {
  buildTree,
  filterNodes,
  flattenTree,
  sortNodes,
  type FilterMode,
  type SortMode,
  type TreeNode,
} from '@/lib/utils/subagent/subagentTree';
import { useSubagentStore, type SubagentNode } from '@/store/chat/useSubagentStore';
import useChatStore from '@/store/useChatStore';

export function useSubagentDashboard(chatIdProp?: string) {
  const t = useTranslations('subagentDashboard');
  const [open, setOpen] = useState(false);
  const [stopAllOpen, setStopAllOpen] = useState(false);
  const [delegationPaused, setDelegationPaused] = useState(false);
  const [sortMode, setSortMode] = useState<SortMode>('spawn');
  const [filterMode, setFilterMode] = useState<FilterMode>('all');
  const [viewMode, setViewMode] = useState<'tree' | 'canvas' | 'insights'>('tree');
  const [detailNode, setDetailNode] = useState<SubagentNode | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);

  const handleOpenDetail = useCallback((node: SubagentNode) => {
    setDetailNode(node);
    setDetailOpen(true);
  }, []);

  const handleCanvasNodeClick = useCallback(
    (taskId: string) => {
      const targetNode = useSubagentStore.getState().nodes[taskId];
      if (targetNode) {
        setViewMode('tree');
        requestAnimationFrame(() => {
          const el = document.querySelector(`[data-subagent-tree-id="${taskId}"]`);
          if (el instanceof HTMLElement) {
            el.scrollIntoView({ behavior: 'smooth', block: 'center' });
            el.classList.add('ring-2', 'ring-primary', 'ring-offset-2', 'rounded-lg', 'transition-all');
            setTimeout(() => el.classList.remove('ring-2', 'ring-primary', 'ring-offset-2', 'rounded-lg'), 2000);
          }
        });
        handleOpenDetail(targetNode);
      } else {
        setViewMode('tree');
        requestAnimationFrame(() => {
          const el = document.querySelector(`[data-subagent-tree-id="${taskId}"]`);
          if (el instanceof HTMLElement) {
            el.scrollIntoView({ behavior: 'smooth', block: 'center' });
            el.classList.add('ring-2', 'ring-primary', 'ring-offset-2', 'rounded-lg', 'transition-all');
            setTimeout(() => el.classList.remove('ring-2', 'ring-primary', 'ring-offset-2', 'rounded-lg'), 2000);
          } else {
            toast.error(t('canvasLocateFail'));
          }
        });
      }
    },
    [handleOpenDetail, t],
  );
  const nodes = useSubagentStore((s) => s.nodes);
  const fissionBatch = useSubagentStore((s) => s.fissionBatch);
  const storeChatId = useChatStore((s) => s.chatId);
  const chatId = chatIdProp ?? storeChatId;
  const treeNodes = useMemo(() => buildTree(nodes), [nodes]);

  const displayNodes = useMemo(() => {
    const sorted = sortNodes(treeNodes, sortMode);
    return filterNodes(sorted, filterMode);
  }, [treeNodes, sortMode, filterMode]);

  const displayFlatNodes = useMemo(() => flattenTree(displayNodes), [displayNodes]);

  const runningCount = useMemo(() => Object.values(nodes).filter((n) => n.status === 'running').length, [nodes]);

  const fetchDelegationPauseStatus = useCallback(async () => {
    if (!chatId) {
      return;
    }
    try {
      const res = await fetchWithTimeout(`/chats/${chatId}/subagents/delegation/status`);
      const json = await res.json();
      setDelegationPaused(Boolean(json.data?.paused));
    } catch {
      // non-blocking
    }
  }, [chatId]);

  const handleToggleDelegationPause = useCallback(async () => {
    if (!chatId) {
      return;
    }
    const endpoint = delegationPaused ? 'resume' : 'pause';
    try {
      const res = await fetchWithTimeout(`/chats/${chatId}/subagents/delegation/${endpoint}`, { method: 'POST' });
      if (!res.ok) {
        toast.error(t(delegationPaused ? 'delegationResumeFailed' : 'delegationPauseFailed'));
        return;
      }
      setDelegationPaused(!delegationPaused);
      toast.success(t(delegationPaused ? 'delegationResumeSuccess' : 'delegationPauseSuccess'));
    } catch {
      toast.error(t(delegationPaused ? 'delegationResumeNetworkError' : 'delegationPauseNetworkError'));
    }
  }, [chatId, delegationPaused, t]);

  const handleStopAll = useCallback(async () => {
    if (!chatId) {
      return;
    }
    try {
      const res = await fetchWithTimeout(`/chats/${chatId}/subagents/cancel-all`, { method: 'POST' });
      if (!res.ok) {
        toast.error(t('stopAllFailed'));
        return;
      }
      const runningIds = Object.values(useSubagentStore.getState().nodes)
        .filter((node) => node.status === 'running')
        .map((node) => node.task_id);
      for (const taskId of runningIds) {
        useSubagentStore.getState().completeNode(taskId, 'cancelled');
      }
      toast.success(t('stopAllSuccess'));
    } catch {
      toast.error(t('stopAllNetworkError'));
    }
  }, [chatId, t]);

  const prevChatIdRef = useRef(chatId);
  useEffect(() => {
    const prev = prevChatIdRef.current;
    // Leaving a chat empties the tree; an id arriving where there was none leaves what the stream put there alone.
    if (prev && prev !== chatId) {
      useSubagentStore.getState().clear();
    }
    prevChatIdRef.current = chatId;
  }, [chatId]);

  useEffect(() => {
    if (!chatId) {
      return;
    }
    const handleSseEvent = (event: Event) => {
      const customEvent = event as CustomEvent<{ chat_id?: string; tree?: SubagentNode[] }>;
      if (customEvent.detail?.chat_id && customEvent.detail.chat_id !== chatId) {
        return;
      }
      if (Array.isArray(customEvent.detail?.tree)) {
        useSubagentStore.getState().setNodes(customEvent.detail.tree);
        return;
      }
      void useSubagentStore.getState().fetchSubagents(chatId);
    };
    window.addEventListener('subagents_updated', handleSseEvent);
    const handleOpenDashboard = (event: Event) => {
      const customEvent = event as CustomEvent<{ taskId?: string }>;
      const targetTaskId = customEvent.detail?.taskId;
      setOpen(true);
      if (targetTaskId) {
        setViewMode('tree');
        requestAnimationFrame(() => {
          const el = document.querySelector(`[data-subagent-tree-id="${targetTaskId}"]`);
          if (el instanceof HTMLElement) {
            el.scrollIntoView({ behavior: 'smooth', block: 'center' });
            el.classList.add('ring-2', 'ring-primary', 'ring-offset-2', 'rounded-lg', 'transition-all');
            setTimeout(() => el.classList.remove('ring-2', 'ring-primary', 'ring-offset-2', 'rounded-lg'), 2000);
          }
        });
      }
    };
    window.addEventListener('open_subagent_dashboard', handleOpenDashboard);
    return () => {
      window.removeEventListener('subagents_updated', handleSseEvent);
      window.removeEventListener('open_subagent_dashboard', handleOpenDashboard);
    };
  }, [chatId]);

  useEffect(() => {
    if (!chatId) {
      return;
    }
    // Keep the synchronous effect body free of state updates; the network refresh runs off it.
    queueMicrotask(() => {
      void fetchDelegationPauseStatus();
    });
  }, [chatId, open, fetchDelegationPauseStatus]);

  useEffect(() => {
    if (!chatId) {
      return;
    }
    void useSubagentStore.getState().fetchSubagents(chatId);
    const poll = window.setInterval(() => {
      if (Object.keys(useSubagentStore.getState().nodes).length > 0) {
        window.clearInterval(poll);
        return;
      }
      void useSubagentStore.getState().fetchSubagents(chatId);
    }, 2000);
    const stopPoll = window.setTimeout(() => window.clearInterval(poll), 30_000);
    return () => {
      window.clearInterval(poll);
      window.clearTimeout(stopPoll);
    };
  }, [chatId, open]);

  return {
    open,
    setOpen,
    stopAllOpen,
    setStopAllOpen,
    delegationPaused,
    sortMode,
    setSortMode,
    filterMode,
    setFilterMode,
    viewMode,
    setViewMode,
    detailNode,
    detailOpen,
    setDetailOpen,
    handleOpenDetail,
    handleCanvasNodeClick,
    nodes,
    fissionBatch,
    chatId,
    treeNodes,
    displayNodes,
    displayFlatNodes,
    runningCount,
    handleToggleDelegationPause,
    handleStopAll,
  };
}
