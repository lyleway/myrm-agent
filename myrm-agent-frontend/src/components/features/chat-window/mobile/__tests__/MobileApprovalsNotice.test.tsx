import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { MobileApprovalsNotice } from '../MobileApprovalsNotice';

vi.mock('next-intl', () => ({
  useTranslations: (namespace: string) => (key: string, values?: Record<string, unknown>) =>
    `${namespace}.${key}${values ? ` ${JSON.stringify(values)}` : ''}`,
}));

afterEach(cleanup);

const idle = { desktopOnly: 0, sessionEnded: false, waitingWhileHidden: 0, reopenDrawer: () => undefined };

describe('MobileApprovalsNotice', () => {
  it('says nothing when the computer holds nothing the phone cannot decide', () => {
    const { container } = render(<MobileApprovalsNotice {...idle} />);

    expect(container).toBeEmptyDOMElement();
  });

  it('counts the approvals that need the computer, with no drawer entry', () => {
    render(<MobileApprovalsNotice {...idle} desktopOnly={2} />);

    expect(screen.getByText('agent.mobileCommand.approvalsDesktopOnly {"count":2}')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('offers the drawer back while requests of this chat wait behind a hidden drawer', () => {
    const reopenDrawer = vi.fn();
    render(<MobileApprovalsNotice {...idle} waitingWhileHidden={2} reopenDrawer={reopenDrawer} />);

    expect(screen.getByText('agent.mobileCommand.approvalsWaitingHere {"count":2}')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'agent.mobileCommand.approvalsReview' }));
    expect(reopenDrawer).toHaveBeenCalledOnce();
  });

  it('says the session ended, and neither counts the approvals nor offers the drawer', () => {
    render(<MobileApprovalsNotice {...idle} desktopOnly={2} waitingWhileHidden={1} sessionEnded />);

    expect(screen.getByText('agent.mobileCommand.approvalsSessionEnded')).toBeInTheDocument();
    expect(screen.queryByText(/approvalsDesktopOnly/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
