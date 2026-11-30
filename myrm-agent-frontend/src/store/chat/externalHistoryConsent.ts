/**
 * [INPUT]
 * ./types::AgentConfig (POS: 会话级智能体配置，含直连的外部 Agent 与同意共享对话的记录)
 *
 * [OUTPUT]
 * consentsToShareChat: 用户是否已同意把这个对话更早的消息交给当前直连的外部 Agent
 *
 * [POS]
 * 把对话交给一个聊天里没用过的外部 Agent 是数据的新去向，必须用户明确同意（服务端只在收到同意时才放行）。
 * 同意绑定「对话 + Agent」两者：`agentConfig` 在切换对话时不会重置，只比较 Agent 会让一个对话里的同意在另一个对话里生效。
 */

import type { AgentConfig } from './types';

type ConsentFields = Pick<AgentConfig, 'forceExternalAgent' | 'externalHistoryConsent'>;

export function consentsToShareChat(config: ConsentFields | null | undefined, chatId: string | undefined): boolean {
  const consent = config?.externalHistoryConsent;
  return Boolean(consent && consent.chatId === chatId && consent.agent === config?.forceExternalAgent);
}
