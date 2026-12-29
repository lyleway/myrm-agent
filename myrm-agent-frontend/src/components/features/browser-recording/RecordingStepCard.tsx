'use client';

import React from 'react';
import { cn } from '@/lib/utils/classnameUtils';
import {
  MousePointerClick,
  MousePointer2,
  Type,
  ChevronDown,
  CheckSquare,
  Navigation,
  Upload,
  Trash2,
  Lock,
} from 'lucide-react';
import { useTranslations } from 'use-intl';
import type { RecordedStep } from '@/store/useBrowserRecordingStore';
import { REVEAL_ON_HOVER } from '@/lib/utils/a11y';

const ACTION_ICONS: Record<string, React.ElementType> = {
  click: MousePointerClick,
  dblclick: MousePointerClick,
  type: Type,
  fill: Type,
  select: ChevronDown,
  check: CheckSquare,
  uncheck: CheckSquare,
  navigate: Navigation,
  upload: Upload,
  press: Type,
  hover: MousePointer2,
};

const ACTION_LABEL_KEYS: Record<string, string> = {
  click: 'actionClick',
  dblclick: 'actionDblclick',
  type: 'actionType',
  fill: 'actionFill',
  select: 'actionSelect',
  check: 'actionCheck',
  uncheck: 'actionUncheck',
  navigate: 'actionNavigate',
  upload: 'actionUpload',
  press: 'actionPressKey',
  scroll: 'actionScroll',
  hover: 'actionHover',
  drag: 'actionDrag',
};

interface RecordingStepCardProps {
  step: RecordedStep;
  onDelete?: (seq: number) => void;
  readonly?: boolean;
}

const RecordingStepCard: React.FC<RecordingStepCardProps> = ({ step, onDelete, readonly }) => {
  const t = useTranslations('chat.browserRecording');
  const Icon = ACTION_ICONS[step.action] || MousePointerClick;
  const labelKey = ACTION_LABEL_KEYS[step.action];
  const label = labelKey ? t(labelKey) : step.action;
  const displayValue =
    step.action === 'select' && step.label
      ? `${step.value} (${step.label})`
      : step.action === 'press' && step.modifiers && step.modifiers.length > 0
        ? `${step.modifiers.map((m) => m.charAt(0).toUpperCase() + m.slice(1)).join('+')}+${step.value}`
        : step.value;

  return (
    <div
      className={cn(
        'group flex items-start gap-2 p-2 rounded-lg border border-border',
        'bg-card hover:bg-accent/50 transition-colors',
      )}
    >
      <div className="flex-shrink-0 mt-0.5">
        <div className={cn('w-7 h-7 rounded-md flex items-center justify-center', 'bg-primary/10 text-primary')}>
          <Icon size={14} />
        </div>
      </div>

      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-1.5">
          <span className="text-xs font-medium text-muted-foreground">{step.seq}.</span>
          <span className="text-sm font-medium">{label}</span>
          {step.isPassword && <Lock size={12} className="text-destructive-text" />}
        </div>

        {step.elementText && <p className="text-xs text-muted-foreground truncate mt-0.5">{step.elementText}</p>}

        {displayValue && !step.isPassword && (
          <p className="text-xs text-muted-foreground/70 truncate mt-0.5 font-mono">{displayValue}</p>
        )}
        {step.value && step.isPassword && <p className="text-xs text-destructive-text mt-0.5 font-mono">***</p>}

        {step.screenshotB64 && (
          <div className="mt-1.5 rounded overflow-hidden border border-border max-h-24">
            <img
              src={`data:image/png;base64,${step.screenshotB64}`}
              alt={t('stepScreenshotAlt', { seq: step.seq })}
              className="w-full h-auto object-cover"
              loading="lazy"
            />
          </div>
        )}
      </div>

      {!readonly && onDelete && (
        <button
          type="button"
          onClick={() => onDelete(step.seq)}
          className={cn(
            'flex-shrink-0 p-1 rounded',
            REVEAL_ON_HOVER,
            'text-muted-foreground hover:text-destructive-text transition-all',
          )}
          aria-label={t('deleteStep')}
        >
          <Trash2 size={14} />
        </button>
      )}
    </div>
  );
};

export default React.memo(RecordingStepCard);
