/**
 * @vitest-environment jsdom
 */

import React from 'react';
import { afterEach, describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import type { AbstractIntlMessages } from 'next-intl';
import { SkillsSectionPanel } from '../SkillsSectionPanel';
import type { Skill } from '@/store/skill/types';
import en from '../../../../../../locales/en.json';
import zh from '../../../../../../locales/zh.json';

// The global setup stubs next-intl with an identity translator; the copy test below needs the real one.
const { createTranslator } = await vi.importActual<typeof import('next-intl')>('next-intl');

type Translate = (key: string, values?: Record<string, string | number>) => string;

// `useTranslations` is untyped in the app, so the panel props take free-form keys; mirror that here.
const translatorFor = (locale: string, messages: AbstractIntlMessages, namespace: string): Translate =>
  createTranslator({ locale, messages, namespace }) as Translate;

describe('SkillsSectionPanel', () => {
  const mockSkills: Skill[] = [
    {
      id: 'skill-1',
      name: 'code_runner',
      description: 'Run python code',
      agent_id: 'test-agent',
    } as unknown as Skill,
    {
      id: 'skill-2',
      name: 'pdf_extractor',
      description: 'Extract PDF text',
      agent_id: 'test-agent',
    } as unknown as Skill,
  ];

  const defaultProps = {
    enabledSkills: mockSkills,
    agentId: 'test-agent',
    localSkillIds: [] as string[],
    setLocalSkillIds: vi.fn(),
    localSkillConfigs: {},
    setLocalSkillConfigs: vi.fn(),
    onOpenSettingsSheet: vi.fn(),
    t: (key: string) => key,
    tPanel: (key: string) => key,
  };

  it('renders pure instruction notice and select all button when no skills equipped', () => {
    render(<SkillsSectionPanel {...defaultProps} localSkillIds={[]} />);

    expect(screen.getByText('(skillsZone.pureInstructionNotice)')).toBeDefined();
    expect(screen.getByText('skillsZone.emptyExplanation')).toBeDefined();
    expect(screen.getByRole('button', { name: 'skillsZone.selectAll' })).toBeDefined();
    expect(screen.queryByRole('button', { name: 'skillsZone.clearAll' })).toBeNull();
  });

  it('calls setLocalSkillIds and setLocalSkillConfigs when select all is clicked', () => {
    const setLocalSkillIds = vi.fn();
    const setLocalSkillConfigs = vi.fn();

    render(
      <SkillsSectionPanel
        {...defaultProps}
        localSkillIds={[]}
        setLocalSkillIds={setLocalSkillIds}
        setLocalSkillConfigs={setLocalSkillConfigs}
      />,
    );

    const selectAllBtn = screen.getByRole('button', { name: 'skillsZone.selectAll' });
    fireEvent.click(selectAllBtn);

    expect(setLocalSkillIds).toHaveBeenCalledWith(['skill-1', 'skill-2']);
    expect(setLocalSkillConfigs).toHaveBeenCalled();
  });

  it('renders clear all button and hides select all when all skills equipped', () => {
    render(<SkillsSectionPanel {...defaultProps} localSkillIds={['skill-1', 'skill-2']} />);

    expect(screen.queryByText('(skillsZone.pureInstructionNotice)')).toBeNull();
    expect(screen.queryByText('skillsZone.emptyExplanation')).toBeNull();
    expect(screen.queryByRole('button', { name: 'skillsZone.selectAll' })).toBeNull();
    expect(screen.getByRole('button', { name: 'skillsZone.clearAll' })).toBeDefined();
  });

  it('calls clearAll to reset skill IDs and configs', () => {
    const setLocalSkillIds = vi.fn();
    const setLocalSkillConfigs = vi.fn();

    render(
      <SkillsSectionPanel
        {...defaultProps}
        localSkillIds={['skill-1', 'skill-2']}
        setLocalSkillIds={setLocalSkillIds}
        setLocalSkillConfigs={setLocalSkillConfigs}
      />,
    );

    const clearAllBtn = screen.getByRole('button', { name: 'skillsZone.clearAll' });
    fireEvent.click(clearAllBtn);

    expect(setLocalSkillIds).toHaveBeenCalledWith([]);
    expect(setLocalSkillConfigs).toHaveBeenCalledWith({});
  });

  describe('instances of the equipped skills', () => {
    afterEach(() => {
      vi.unstubAllGlobals();
    });

    it('asks for the instances of the equipped skills only', async () => {
      const fetchMock = vi.fn<(url: string) => Promise<Response>>(
        async () => new Response(JSON.stringify({ instances: ['work'] })),
      );
      vi.stubGlobal('fetch', fetchMock);

      render(<SkillsSectionPanel {...defaultProps} localSkillIds={['skill-1']} />);

      await waitFor(() => expect(fetchMock).toHaveBeenCalled());
      expect(new Set(fetchMock.mock.calls.map(([url]) => url))).toEqual(
        new Set(['/api/v1/skills/code_runner/instances']),
      );
    });

    it('asks for nothing when no skill is equipped', () => {
      const fetchMock = vi.fn();
      vi.stubGlobal('fetch', fetchMock);

      render(<SkillsSectionPanel {...defaultProps} localSkillIds={[]} />);

      expect(fetchMock).not.toHaveBeenCalled();
    });
  });

  // The panel's copy lives in two namespaces, `agent.configEditor` for `t` and `agent.configPanel` for `tPanel`;
  // wiring either to the other renders raw key paths.
  it.each([
    ['en', en],
    ['zh', zh],
  ])('phrases the panel from the real %s messages', (locale, messages) => {
    const t = translatorFor(locale, messages, 'agent.configEditor');
    const tPanel = translatorFor(locale, messages, 'agent.configPanel');
    const { configEditor, configPanel } = messages.agent;

    render(<SkillsSectionPanel {...defaultProps} t={t} tPanel={tPanel} />);

    expect(screen.getByPlaceholderText(configEditor.searchPlaceholder)).toBeDefined();
    expect(screen.getByRole('button', { name: configEditor.addMore })).toBeDefined();
    expect(screen.getByRole('button', { name: configPanel.skillsZone.selectAll })).toBeDefined();
    expect(screen.getByText(`(${configPanel.skillsZone.pureInstructionNotice})`)).toBeDefined();
  });
});
