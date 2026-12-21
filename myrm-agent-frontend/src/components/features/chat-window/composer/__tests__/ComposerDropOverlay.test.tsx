/**
 * The overlay words itself by what is dragged, and the files text names the limit the composer enforces.
 */
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const stableT = vi.hoisted(
  () => (key: string, values?: Record<string, unknown>) => (values ? `${key}:${JSON.stringify(values)}` : key),
);

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));

import { ComposerDropOverlay } from '../ComposerDropOverlay';

describe('ComposerDropOverlay', () => {
  it('names the limit of files it takes', () => {
    render(<ComposerDropOverlay kind="files" maxFiles={20} />);

    expect(screen.getByText('dragDrop.title')).toBeInTheDocument();
    expect(screen.getByText('dragDrop.description:{"max":20}')).toBeInTheDocument();
  });

  it('says a chat will be cited when a chat is dragged', () => {
    render(<ComposerDropOverlay kind="session" maxFiles={20} />);

    expect(screen.getByText('dragDrop.sessionTitle')).toBeInTheDocument();
    expect(screen.getByText('dragDrop.sessionDescription')).toBeInTheDocument();
  });

  it('says a link will be cited when a link is dragged', () => {
    render(<ComposerDropOverlay kind="link" maxFiles={20} />);

    expect(screen.getByText('dragDrop.linkTitle')).toBeInTheDocument();
    expect(screen.getByText('dragDrop.linkDescription')).toBeInTheDocument();
  });
});
