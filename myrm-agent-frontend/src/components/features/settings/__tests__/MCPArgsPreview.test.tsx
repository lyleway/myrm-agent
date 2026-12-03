/** @vitest-environment jsdom */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));

import { TooltipProvider } from '@/components/primitives/tooltip';
import type { MCPServiceConfig } from '@/store/config/types';

import { MCPArgsPreview } from '../mcp/MCPArgsPreview';
import { MCPConfigEditor } from '../mcp/MCPConfigEditor';

const stdioServer: MCPServiceConfig = {
  name: 'local',
  type: 'stdio',
  command: 'npx',
  description: '',
  enabled: true,
};

const renderEditor = (formData: MCPServiceConfig, rawArgsInput: string) =>
  render(
    <TooltipProvider>
      <MCPConfigEditor
        show
        editingIndex={null}
        formData={formData}
        rawArgsInput={rawArgsInput}
        errors={{}}
        isValidating={false}
        validationSuccess={false}
        validationError=""
        validationLatency={null}
        scanFindings={[]}
        isLiveScanning={false}
        connectionTypeOptions={[]}
        pendingDescriptionChoice={null}
        onFormDataChange={vi.fn()}
        onRawArgsInputChange={vi.fn()}
        onSave={vi.fn()}
        onCancel={vi.fn()}
        onConfirmDescription={vi.fn()}
        onCancelDescriptionChoice={vi.fn()}
      />
    </TooltipProvider>,
  );

describe('MCPArgsPreview', () => {
  it('renders nothing for an empty or blank input', () => {
    const { container, rerender } = render(<MCPArgsPreview rawArgsInput="" />);
    expect(container).toBeEmptyDOMElement();

    rerender(<MCPArgsPreview rawArgsInput={'  \n '} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('previews a JSON array as the quoted argument list and drops blank entries', () => {
    render(<MCPArgsPreview rawArgsInput={'["-y", "mcp-server-example", " ", 3]'} />);

    expect(screen.getByText('mcpArgsPreview')).toBeTruthy();
    expect(screen.getByText('["-y", "mcp-server-example", "3"]')).toBeTruthy();
  });

  it('previews one argument per line when the input is not a JSON array', () => {
    render(<MCPArgsPreview rawArgsInput={'-y\n\nmcp-server-example\n'} />);

    expect(screen.getByText('["-y", "mcp-server-example"]')).toBeTruthy();
  });

  it('reports a bracketed input that is not valid JSON, with the parser message', () => {
    render(<MCPArgsPreview rawArgsInput="[-y, mcp-server]" />);

    expect(screen.getByText(/^mcpArgsErrorParse: .+/)).toBeTruthy();
  });

  it('is shown by the editor under the arguments box of a stdio server', () => {
    renderEditor(stdioServer, '-y\nmcp-server-example');

    expect(screen.getByText('["-y", "mcp-server-example"]')).toBeTruthy();
  });

  it('is not shown by the editor for a server that has no arguments box', () => {
    renderEditor({ ...stdioServer, type: 'streamable_http', url: 'https://mcp.example.com/mcp' }, '-y');

    expect(screen.queryByText('mcpArgsPreview')).toBeNull();
  });
});
