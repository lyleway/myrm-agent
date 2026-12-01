/** @vitest-environment jsdom */
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const stableT = (key: string, values?: Record<string, string>) => (values ? `${key}:${values.backend}` : key);

const mocks = vi.hoisted(() => ({ writeToClipboard: vi.fn() }));

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/lib/utils/clipboardUtils', () => ({ writeToClipboard: mocks.writeToClipboard }));

import ExternalAgentManualInstallDialog from '../ExternalAgentManualInstallDialog';

const COMMAND = 'npm install -g @openai/codex';

const renderDialog = () => {
  const props = { open: true, onOpenChange: vi.fn(), backend: 'codex', command: COMMAND, onCheck: vi.fn() };
  render(<ExternalAgentManualInstallDialog {...props} />);
  return props;
};

describe('ExternalAgentManualInstallDialog', () => {
  beforeEach(() => {
    mocks.writeToClipboard.mockReset();
    mocks.writeToClipboard.mockResolvedValue(true);
  });

  it('shows the command that installs the agent by hand, with the steps around it', () => {
    renderDialog();

    expect(screen.getByText('manualInstallTitle:codex')).toBeInTheDocument();
    expect(screen.getByText(COMMAND)).toBeInTheDocument();
    expect(screen.getByText('manualInstallStepNode')).toBeInTheDocument();
    expect(screen.getByText('manualInstallStepRun')).toBeInTheDocument();
    expect(screen.getByText('manualInstallStepCheck:codex')).toBeInTheDocument();
  });

  it('copies the command', async () => {
    renderDialog();

    await userEvent.click(screen.getByRole('button', { name: 'terminalLoginCopy' }));

    expect(mocks.writeToClipboard).toHaveBeenCalledWith(COMMAND, true);
  });

  it('has the page look for the CLI again, and closes, when the user says the install is done', async () => {
    const props = renderDialog();

    await userEvent.click(screen.getByRole('button', { name: 'terminalLoginCheck' }));

    expect(props.onCheck).toHaveBeenCalledTimes(1);
    expect(props.onOpenChange).toHaveBeenCalledWith(false);
  });

  it('closes without looking again when the user gives up', async () => {
    const props = renderDialog();

    await userEvent.click(screen.getByRole('button', { name: 'installClose' }));

    expect(props.onCheck).not.toHaveBeenCalled();
    expect(props.onOpenChange).toHaveBeenCalledWith(false);
  });
});
