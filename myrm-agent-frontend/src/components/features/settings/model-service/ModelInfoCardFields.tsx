'use client';

import { memo, type ReactNode } from 'react';
import { Eye, HelpCircle } from 'lucide-react';
import { cn } from '@/lib/utils/classnameUtils';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/primitives/tooltip';

export const CapabilityIcon = memo<{
  enabled?: boolean;
  icon: ReactNode;
  label: string;
}>(({ enabled, icon, label }) => (
  <TooltipProvider>
    <Tooltip>
      <TooltipTrigger asChild>
        <div
          className={cn(
            'flex items-center justify-center w-8 h-8 rounded-lg transition-all',
            enabled ? 'bg-primary/15 text-foreground' : 'bg-muted text-muted-foreground/20',
          )}
        >
          {icon}
        </div>
      </TooltipTrigger>
      <TooltipContent>
        <span>{label}</span>
      </TooltipContent>
    </Tooltip>
  </TooltipProvider>
));
CapabilityIcon.displayName = 'CapabilityIcon';

export const EditableField = memo<{
  label: string;
  value: string | number | undefined;
  type?: 'text' | 'number';
  placeholder?: string;
  tooltip?: string;
  onChange: (value: string) => void;
}>(({ label, value, type = 'text', placeholder, tooltip, onChange }) => (
  <div className="flex items-center justify-between py-2 border-b border-border/50 last:border-b-0">
    <div className="flex items-center gap-1">
      <span className="text-sm text-muted-foreground">{label}</span>
      {tooltip && (
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <HelpCircle className="w-3.5 h-3.5 text-muted-foreground/50 cursor-help" />
            </TooltipTrigger>
            <TooltipContent>
              <span>{tooltip}</span>
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      )}
    </div>
    <input
      type={type}
      value={value ?? ''}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      className="w-32 px-2 py-1 text-sm text-right bg-background border border-border rounded focus:outline-none focus:ring-1 focus:ring-primary"
    />
  </div>
));
EditableField.displayName = 'EditableField';

export interface VisionTriStateControlProps {
  /** User explicit override: `undefined` = Auto, `true` = On, `false` = Off. */
  value: boolean | undefined;
  label: string;
  hint: string;
  autoLabel: string;
  enabledLabel: string;
  disabledLabel: string;
  onChange: (value: boolean | undefined) => void;
}

const VISION_MODES: ReadonlyArray<{
  key: 'auto' | 'enabled' | 'disabled';
  value: boolean | undefined;
}> = [
  { key: 'auto', value: undefined },
  { key: 'enabled', value: true },
  { key: 'disabled', value: false },
];

export const VisionTriStateControl = memo<VisionTriStateControlProps>(
  ({ value, label, hint, autoLabel, enabledLabel, disabledLabel, onChange }) => {
    const labels: Record<'auto' | 'enabled' | 'disabled', string> = {
      auto: autoLabel,
      enabled: enabledLabel,
      disabled: disabledLabel,
    };

    return (
      <div className="flex items-center justify-between gap-2 pt-2 border-t border-border/40">
        <div className="flex items-center gap-1.5 min-w-0">
          <Eye className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
          <span className="text-xs text-muted-foreground">{label}</span>
          <TooltipProvider>
            <Tooltip>
              <TooltipTrigger asChild>
                <HelpCircle className="w-3.5 h-3.5 text-muted-foreground/50 cursor-help shrink-0" />
              </TooltipTrigger>
              <TooltipContent>
                <span>{hint}</span>
              </TooltipContent>
            </Tooltip>
          </TooltipProvider>
        </div>
        <div
          role="group"
          aria-label={label}
          className="inline-flex rounded-lg border border-border/60 bg-background p-0.5 shrink-0"
        >
          {VISION_MODES.map((mode) => {
            const selected = value === mode.value;
            return (
              <button
                key={mode.key}
                type="button"
                aria-pressed={selected}
                onClick={() => onChange(mode.value)}
                className={cn(
                  'px-2 py-0.5 text-xs rounded-md transition-colors',
                  selected
                    ? 'bg-primary text-primary-foreground font-medium'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {labels[mode.key]}
              </button>
            );
          })}
        </div>
      </div>
    );
  },
);
VisionTriStateControl.displayName = 'VisionTriStateControl';
