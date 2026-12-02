/**
 * [INPUT]
 * - @/store/chat/types::ProgressItem (POS: 进度步骤)
 * - ./utils::isDelegationToolLine (POS: 外部 agent 委派的单次工具调用步骤)
 *
 * [OUTPUT]
 * - settleInterruptedTools: 回合结束后仍没有结果的委派工具调用，按「已中断」呈现。
 *
 * [POS]
 * 委派的工具调用先以没有状态的步骤出现，结果到达时才带上状态。回合被 Stop、失败或连接中断截断后，没有结果的调用
 * 不会再有状态：回合不在进行时它既不是「进行中」，也不能画成「已完成」，所以按被取消的工具调用同样的警告样式展示。
 * 实时流与重载的历史走同一条规则。
 */

import type { ProgressItem } from '@/store/chat/types';
import { isDelegationToolLine } from './utils';

/** A delegated tool call that was announced and never reported a result. */
const hasNoResult = (step: ProgressItem): boolean => !step.status && !step.error && isDelegationToolLine(step);

/**
 * The steps as they read once the turn is over. A delegated tool call without a result was cut off, and drawn as
 * finished it would claim a result nobody saw: it reads as interrupted, the way a cancelled call of the agent's own
 * does. While the turn runs such a call is only in flight, and the steps come back as they are.
 */
export const settleInterruptedTools = (steps: ProgressItem[], loading: boolean, interrupted: string): ProgressItem[] =>
  loading || !steps.some(hasNoResult)
    ? steps
    : steps.map((step) => (hasNoResult(step) ? { ...step, status: 'warning' as const, error: interrupted } : step));
