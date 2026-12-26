'use client';

/**
 * [INPUT]
 * - @/components/features/message-box/ContextUsageIndicator (POS: 上下文用量环)
 * - @/components/features/message-input-actions/{ReadinessBadge,EnvironmentShield} (POS: 就绪度与运行环境防护)
 * - ../LivenessIndicator (POS: Agent 状态灯)
 * - ./ComposerTelemetryPill (POS: 统一遥测胶囊：Token / Cache / 花费 / 预算 / 模型单价)
 *
 * [OUTPUT]
 * - ComposerStatusIndicators: 输入区右侧发送按钮前的精简状态指示簇。
 *
 * [POS]
 * 只读或按需展开的轻量状态指示，无消耗时整簇几乎零占位。
 */
import ContextUsageIndicator from '@/components/features/message-box/ContextUsageIndicator';
import EnvironmentShield from '@/components/features/message-input-actions/EnvironmentShield';
import ReadinessBadge from '@/components/features/message-input-actions/ReadinessBadge';

import LivenessIndicator from '../LivenessIndicator';
import { ComposerTelemetryPill } from './ComposerTelemetryPill';

export function ComposerStatusIndicators() {
  return (
    <div className="flex items-center gap-1.5">
      <ReadinessBadge />
      <LivenessIndicator />
      <EnvironmentShield />
      <ContextUsageIndicator />
      <ComposerTelemetryPill />
    </div>
  );
}
