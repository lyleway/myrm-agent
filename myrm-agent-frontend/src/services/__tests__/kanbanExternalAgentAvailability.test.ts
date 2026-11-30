import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiRequest } from '@/lib/api';
import { getExternalAgentAvailability } from '@/services/kanban';

vi.mock('@/lib/api', () => ({
  API_BASE_URL: '',
  apiRequest: vi.fn(),
  fetchWithTimeout: vi.fn(),
}));

const apiRequestMock = vi.mocked(apiRequest);

describe('getExternalAgentAvailability', () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
  });

  it.each([true, false])('answers what the server says (%s), asking without an error notice', async (available) => {
    apiRequestMock.mockResolvedValue({ available });

    await expect(getExternalAgentAvailability()).resolves.toBe(available);

    // A failed question is not worth a notice: the choice is only an extra.
    expect(apiRequestMock).toHaveBeenCalledWith('/kanban/external-agents/availability', { silent: true });
  });

  it('counts a failed question as no, so an older server or a dropped request never offers the choice', async () => {
    apiRequestMock.mockRejectedValue(new Error('404'));

    await expect(getExternalAgentAvailability()).resolves.toBe(false);
  });
});
