'use client';

/**
 * KanbanExecutorSelect — the dropdown that picks what runs a task or a race lane: the built-in worker (the empty
 * choice) or one of the user's external agents.
 *
 * [OUTPUT]
 * - Default export <KanbanExecutorSelect /> — a controlled select over the given external agents.
 *
 * [POS]
 * The one executor picker shared by the add form, the task drawer and the race start form, so the choice looks and
 * behaves the same everywhere. It lists what its caller passes (see `executorChoices`), and the caller offers it only
 * when there is something to choose.
 */

import { COMPACT_FIELD_CLASS } from './kanban-styles';

interface KanbanExecutorSelectProps {
  /** The external agents on offer (see `executorChoices`). */
  choices: string[];
  /** The chosen external agent; empty for the built-in worker. */
  value: string;
  /** What the empty choice reads (the built-in worker, or "same as the task" for a race lane). */
  emptyLabel: string;
  ariaLabel: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  title?: string;
  /** Replaces the default control look, for a screen whose other controls are smaller. */
  className?: string;
  testId?: string;
}

export default function KanbanExecutorSelect({
  choices,
  value,
  emptyLabel,
  ariaLabel,
  onChange,
  disabled,
  title,
  className,
  testId,
}: KanbanExecutorSelectProps) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
      title={title}
      aria-label={ariaLabel}
      data-testid={testId}
      className={className ?? COMPACT_FIELD_CLASS}
    >
      <option value="">{emptyLabel}</option>
      {choices.map((name) => (
        <option key={name} value={name}>
          {name}
        </option>
      ))}
    </select>
  );
}
