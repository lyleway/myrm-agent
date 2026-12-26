/** @vitest-environment jsdom */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { hydrateRoot, type Root } from 'react-dom/client';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentConfig } from '@/store/chat/types';
import useChatStore from '@/store/useChatStore';
import { elapse, startFakeClock, stopFakeClock } from '@/test-utils/fakeClock';

import SamplePrompts from '../SamplePrompts';

type Slot = 'morning' | 'afternoon' | 'evening' | 'night';

const agentConfigWith = (overrides: Partial<AgentConfig>): AgentConfig => ({
  selectedSkillIds: [],
  selectedMcpNames: [],
  systemPrompt: '',
  useGlobalInstruction: true,
  ...overrides,
});

function setClock(hour: number, minute = 0, second = 0) {
  vi.setSystemTime(new Date(2026, 10, 9, hour, minute, second));
}

const promptCards = (): HTMLElement[] => screen.getAllByRole('button');
const cardTexts = (): string[] => promptCards().map((card) => card.textContent ?? '');
const timeSlotCards = (slot: Slot) => [0, 1, 2, 3].map((i) => `samplePrompts.time_${slot}_${i}`);

describe('SamplePrompts', () => {
  beforeEach(() => {
    startFakeClock();
    setClock(13);
    useChatStore.setState({ actionMode: 'agent', inputMessage: '', agentConfig: null });
  });

  afterEach(() => {
    stopFakeClock();
  });

  describe('time of day', () => {
    it.each<[hour: number, minute: number, slot: Slot]>([
      [0, 0, 'night'],
      [5, 59, 'night'],
      [6, 0, 'morning'],
      [11, 59, 'morning'],
      [12, 0, 'afternoon'],
      [17, 59, 'afternoon'],
      [18, 0, 'evening'],
      [23, 59, 'evening'],
    ])('at %i:%i automatically shows the %s prompts without tab controls', (hour, minute, slot) => {
      setClock(hour, minute);
      render(<SamplePrompts />);

      expect(cardTexts()).toEqual(timeSlotCards(slot));
      expect(screen.queryByRole('button', { name: /^lifeOperator\./ })).toBeNull();
    });

    it('moves the recommendation when the hour changes while the page stays open', async () => {
      setClock(11, 59, 30);
      render(<SamplePrompts />);
      expect(cardTexts()).toEqual(timeSlotCards('morning'));

      await elapse(60_000);

      expect(cardTexts()).toEqual(timeSlotCards('afternoon'));
    });

    it('stops watching the clock after it unmounts', () => {
      const { unmount } = render(<SamplePrompts />);
      expect(vi.getTimerCount()).toBe(1);

      unmount();

      expect(vi.getTimerCount()).toBe(0);
    });
  });

  describe("before the viewer's clock is read", () => {
    const cardsRow = (root: ParentNode = document) => root.querySelector('.snap-x');
    const isHidden = (row: Element | null) => row?.classList.contains('invisible') ?? false;

    let host: HTMLElement;
    let root: Root | undefined;

    beforeEach(() => {
      host = document.body.appendChild(document.createElement('div'));
    });

    afterEach(() => {
      act(() => root?.unmount());
      root = undefined;
      host.remove();
      vi.restoreAllMocks();
    });

    it('keeps the server markup laid out but hidden until the clock is read', () => {
      setClock(15);
      host.innerHTML = renderToString(<SamplePrompts />);

      expect(host.querySelectorAll('button[aria-pressed]')).toHaveLength(0);
      expect(isHidden(cardsRow(host))).toBe(true);
    });

    it("hydrates without mismatch even when the viewer's clock is in another slot", async () => {
      setClock(9);
      host.innerHTML = renderToString(<SamplePrompts />);
      setClock(20);
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
      const recoverable: unknown[] = [];

      await act(async () => {
        root = hydrateRoot(host, <SamplePrompts />, { onRecoverableError: (error) => recoverable.push(error) });
      });

      expect(recoverable).toEqual([]);
      expect(consoleError).not.toHaveBeenCalled();
      expect(cardTexts()).toEqual(timeSlotCards('evening'));
      expect(isHidden(cardsRow(host))).toBe(false);
    });

    it('shows the real slot from the first render when mounted on the client', () => {
      setClock(20);
      render(<SamplePrompts />);

      expect(isHidden(cardsRow())).toBe(false);
      expect(cardTexts()).toEqual(timeSlotCards('evening'));
    });
  });

  describe('custom agent suggestions and interaction', () => {
    it('shows up to four custom suggestion prompts when the active agent provides them', () => {
      useChatStore.setState({
        agentConfig: agentConfigWith({ suggestionPrompts: ['Draft memo', 'Audit SQL'] }),
      });

      render(<SamplePrompts />);

      expect(cardTexts().sort()).toEqual(['Audit SQL', 'Draft memo']);
    });

    it('falls back to time-of-day prompts when suggestionPrompts is empty', () => {
      useChatStore.setState({
        agentConfig: agentConfigWith({ suggestionPrompts: [] }),
      });

      render(<SamplePrompts />);

      expect(cardTexts()).toEqual(timeSlotCards('afternoon'));
    });

    it('fills the composer verbatim when a card is clicked', () => {
      render(<SamplePrompts />);

      fireEvent.click(promptCards()[0]);

      expect(useChatStore.getState().inputMessage).toBe('samplePrompts.time_afternoon_0');
    });
  });
});
