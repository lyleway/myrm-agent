/**
 * [INPUT]
 * - @/hooks/settings/useStoredConfig::useStoredConfig (POS: 设置里存的外部 Agent 清单，读到之前是 undefined)
 * - @/services/kanban::getExternalAgentAvailability (POS: 服务端是否允许这个连接把任务交给外部 Agent)
 * - swr (POS: 同一页多个组件共用一次询问)
 *
 * [OUTPUT]
 * - useRunnableExternalAgents: 这个连接是否被允许指挥外部 Agent，以及任务能交给的外部 Agent 名称（设置里启用的）
 * - executorChoices: 下拉里要列出的名称——在可选的基础上保留已选的那个，没得选且没选时为空
 *
 * [POS]
 * 看板里「由谁执行」选项的唯一数据源。两个答案都到手之前、以及被拒绝的连接上，名称清单是空，选项就不出现，
 * 也不会把一个注定被拒绝的请求发给服务端；`allowed` 让已经交给外部 Agent 的任务在这样的连接上只读。
 */
'use client';

import { useMemo } from 'react';
import useSWR from 'swr';
import { useStoredConfig } from '@/hooks/settings/useStoredConfig';
import { getExternalAgentAvailability } from '@/services/kanban';

const AVAILABILITY_KEY = 'kanban/external-agent-availability';

export interface RunnableExternalAgents {
  allowed: boolean;
  agents: string[];
}

const NONE: RunnableExternalAgents = { allowed: false, agents: [] };

export function useRunnableExternalAgents(): RunnableExternalAgents {
  const stored = useStoredConfig('externalAgents');
  // The answer belongs to the connection, not to a screen: it is asked once and shared by every picker on the page.
  const { data: allowed } = useSWR(AVAILABILITY_KEY, getExternalAgentAvailability, {
    revalidateOnFocus: false,
    shouldRetryOnError: false,
  });
  return useMemo(
    () =>
      allowed
        ? { allowed, agents: (stored?.agents ?? []).filter((agent) => agent.enabled).map((agent) => agent.name) }
        : NONE,
    [allowed, stored],
  );
}

/** An agent already chosen stays listed after it is disabled in Settings, so a dropdown shows what is really set. */
export function executorChoices(runnable: string[], chosen: string): string[] {
  return chosen && !runnable.includes(chosen) ? [chosen, ...runnable] : runnable;
}
