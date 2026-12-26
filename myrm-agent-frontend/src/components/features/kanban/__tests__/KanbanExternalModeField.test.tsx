import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { AutonomyLimit } from '@/components/features/settings/sections/integration/externalAgentModel';
import KanbanExternalModeField from '../KanbanExternalModeField';

const autonomy = vi.hoisted(() => ({ value: 'host' as AutonomyLimit | null }));
const asks = vi.hoisted(() => ({ value: true as boolean | null }));
vi.mock('../useExternalAgentAutonomy', () => ({
  useExternalAgentAutonomy: () => autonomy.value,
  useExternalAgentAskProof: () => asks.value,
}));

const select = () => screen.getByTestId('kanban-create-external-mode') as HTMLSelectElement;

describe('KanbanExternalModeField', () => {
  beforeEach(() => {
    autonomy.value = 'host';
    asks.value = true;
  });

  it('offers asking first and Full Autonomy, showing the chosen one', () => {
    render(<KanbanExternalModeField agent="gemini" value="safe" onChange={vi.fn()} />);

    expect([...select().options].map((option) => option.value)).toEqual(['safe', 'allow_all']);
    expect(select().value).toBe('safe');
    expect(screen.queryByTestId('kanban-create-external-mode-hint')).toBeNull();
  });

  it('does not turn Full Autonomy on until the person has confirmed it', async () => {
    const onChange = vi.fn();
    render(<KanbanExternalModeField agent="gemini" value="safe" onChange={onChange} />);

    await userEvent.selectOptions(select(), 'allow_all');

    expect(await screen.findByRole('alertdialog')).toBeTruthy();
    expect(onChange).not.toHaveBeenCalled();
    expect(select().value).toBe('safe');

    await userEvent.click(screen.getByTestId('confirm-dialog-confirm'));
    expect(onChange).toHaveBeenCalledExactlyOnceWith('allow_all');
  });

  it('keeps asking first when the person backs out of the confirmation', async () => {
    const onChange = vi.fn();
    render(<KanbanExternalModeField agent="gemini" value="safe" onChange={onChange} />);

    await userEvent.selectOptions(select(), 'allow_all');
    await userEvent.click(await screen.findByTestId('confirm-dialog-cancel'));

    expect(onChange).not.toHaveBeenCalled();
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(select().value).toBe('safe');
  });

  it('goes back to asking first without a question, and reminds that the agent acts alone while it does', async () => {
    const onChange = vi.fn();
    render(<KanbanExternalModeField agent="gemini" value="allow_all" onChange={onChange} />);

    expect(screen.getByTestId('kanban-create-external-mode-hint')).toBeTruthy();
    await userEvent.selectOptions(select(), 'safe');

    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(onChange).toHaveBeenCalledExactlyOnceWith('safe');
  });

  it('disables asking first for an engine that does not ask before it acts', () => {
    autonomy.value = 'none';
    asks.value = false;
    render(<KanbanExternalModeField agent="pi" value="safe" onChange={vi.fn()} />);

    const options = [...select().options];
    expect(options.find((option) => option.value === 'safe')?.disabled).toBe(true);
    expect(options.find((option) => option.value === 'allow_all')?.disabled).toBe(false);
    expect(screen.getByTestId('kanban-create-external-mode-no-ask')).toBeTruthy();
  });

  it.each(['none', 'host', 'sandbox'] as const)(
    'tells what Full Autonomy leaves standing for a %s agent',
    async (limit) => {
      autonomy.value = limit;
      render(<KanbanExternalModeField agent="gemini" value="safe" onChange={vi.fn()} />);

      await userEvent.selectOptions(select(), 'allow_all');

      expect(await screen.findByRole('alertdialog')).toHaveTextContent(`externalModeLimit.${limit}`);
    },
  );

  it('renders nothing for an agent whose permissions the choice means nothing for', () => {
    autonomy.value = null;
    const { container } = render(<KanbanExternalModeField agent="aider" value="safe" onChange={vi.fn()} />);

    expect(container).toBeEmptyDOMElement();
  });
});
