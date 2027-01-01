/** @vitest-environment jsdom */

import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@/components/features/app-host/AppHostView', () => ({
  AppHostView: ({ artifactId }: { artifactId: string }) => <div data-testid="host" data-artifact={artifactId} />,
}));
vi.mock('@/lib/router', () => ({
  useParams: () => ({ artifactId: 'art-1' }),
}));

import AppPage from './page';

describe('app host page', () => {
  it('hosts the app the route names', () => {
    render(<AppPage />);

    expect(screen.getByTestId('host')).toHaveAttribute('data-artifact', 'art-1');
  });
});
