'use client';

import { useState, useCallback, useEffect, useMemo } from 'react';
import { Search } from 'lucide-react';
import { Input } from '@/components/primitives/input';
import { Skill } from '@/store/skill/types';
import { AddMoreButton } from './AgentConfigSelectableCard';

import { CoreSkillsZone, PeripheralSkillsZone, AvailableSkillsZone } from './SkillsSectionPanelParts';
import type { AgentSkillConfigMap } from '@/types/agentSkillConfig';
import { getApiUrl } from '@/lib/api-url';

export interface SkillsSectionPanelProps {
  enabledSkills: Skill[];
  agentId?: string;
  localSkillIds: string[];
  setLocalSkillIds: React.Dispatch<React.SetStateAction<string[]>>;
  localSkillConfigs: AgentSkillConfigMap;
  setLocalSkillConfigs: React.Dispatch<React.SetStateAction<AgentSkillConfigMap>>;
  onOpenSettingsSheet: (type: 'skills' | 'mcp') => void;
  /** Translator scoped to `agent.configEditor`. */
  t: (key: string, values?: Record<string, string | number>) => string;
  /** Translator scoped to `agent.configPanel`. */
  tPanel: (key: string) => string;
}

export const SkillsSectionPanel = ({
  enabledSkills,
  agentId,
  localSkillIds,
  setLocalSkillIds,
  localSkillConfigs,
  setLocalSkillConfigs,
  onOpenSettingsSheet,
  t,
  tPanel,
}: SkillsSectionPanelProps) => {
  const [searchQuery, setSearchQuery] = useState('');
  const [instancesBySkillName, setInstancesBySkillName] = useState<Record<string, string[]>>({});

  useEffect(() => {
    const selected = (enabledSkills || []).filter((s) => localSkillIds.includes(s.id));
    if (selected.length === 0) {
      return;
    }

    let cancelled = false;
    const load = async () => {
      const entries = await Promise.all(
        selected.map(async (skill) => {
          try {
            const response = await fetch(getApiUrl(`/skills/${encodeURIComponent(skill.name)}/instances`));
            if (!response.ok) {
              return [skill.name, []] as const;
            }
            const data = (await response.json()) as { instances?: string[] };
            return [skill.name, Array.isArray(data.instances) ? data.instances : []] as const;
          } catch {
            return [skill.name, []] as const;
          }
        }),
      );
      if (!cancelled) {
        setInstancesBySkillName(Object.fromEntries(entries));
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [enabledSkills, localSkillIds]);

  const filteredSkills = (enabledSkills || []).filter((s) => s.name.toLowerCase().includes(searchQuery.toLowerCase()));

  const isOwnSkill = useCallback(
    (skill: Skill) => !skill.scope_agent_id || skill.scope_agent_id === agentId,
    [agentId],
  );

  const ownEnabledSkills = useMemo(
    () => (enabledSkills || []).filter((s) => isOwnSkill(s)),
    [enabledSkills, isOwnSkill],
  );

  const handleSelectAll = useCallback(() => {
    const allIds = ownEnabledSkills.map((s) => s.id);
    setLocalSkillIds(allIds);
    setLocalSkillConfigs((prev) => {
      const next = { ...prev };
      for (const id of allIds) {
        if (!next[id]) {
          next[id] = { is_core: false };
        }
      }
      return next;
    });
  }, [ownEnabledSkills, setLocalSkillIds, setLocalSkillConfigs]);

  const handleClearAll = useCallback(() => {
    setLocalSkillIds([]);
    setLocalSkillConfigs({});
  }, [setLocalSkillIds, setLocalSkillConfigs]);

  const toggleSkill = (id: string) => {
    setLocalSkillIds((prev) => {
      const isSelected = prev.includes(id);
      if (!isSelected) {
        setLocalSkillConfigs((configs) => ({
          ...configs,
          [id]: { ...configs[id], is_core: true },
        }));
        return [...prev, id];
      }
      return prev.filter((x) => x !== id);
    });
  };

  const toggleSkillCore = (id: string) => {
    setLocalSkillConfigs((configs) => {
      const currentIsCore = configs[id]?.is_core ?? true;
      return { ...configs, [id]: { ...configs[id], is_core: !currentIsCore } };
    });
  };

  const handleInstanceChange = (skillId: string, instanceName: string | null) => {
    setLocalSkillConfigs((configs) => ({
      ...configs,
      [skillId]: {
        ...configs[skillId],
        instance_name: instanceName,
      },
    }));
  };

  if (enabledSkills.length === 0) {
    return (
      <div className="space-y-4">
        <div className="py-6 text-center">
          <p className="text-sm text-muted-foreground mb-3">{t('noEnabledSkills')}</p>
        </div>
        <AddMoreButton label={t('addMore')} onClick={() => onOpenSettingsSheet('skills')} />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="relative">
        <Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-muted-foreground/60" />
        <Input
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder={t('searchPlaceholder')}
          className="pl-10 h-10 bg-muted/40 border-0 rounded-xl placeholder:text-muted-foreground/50 focus:bg-muted/60 transition-colors"
        />
      </div>

      <div className="flex items-center justify-between gap-2 px-1 text-xs">
        <div className="flex items-center gap-1.5 text-muted-foreground">
          <span className="font-semibold text-foreground tabular-nums">
            {localSkillIds.length} / {ownEnabledSkills.length}
          </span>
          <span>{tPanel('skillsZone.equippedCountSuffix')}</span>
          {localSkillIds.length === 0 && (
            <span className="text-[11px] text-muted-foreground/75">({tPanel('skillsZone.pureInstructionNotice')})</span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {localSkillIds.length < ownEnabledSkills.length && (
            <button
              type="button"
              onClick={handleSelectAll}
              className="text-xs px-2 py-0.5 rounded-md hover:bg-muted text-primary font-medium transition-colors cursor-pointer"
            >
              {tPanel('skillsZone.selectAll')}
            </button>
          )}
          {localSkillIds.length > 0 && (
            <button
              type="button"
              onClick={handleClearAll}
              className="text-xs px-2 py-0.5 rounded-md hover:bg-muted text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
            >
              {tPanel('skillsZone.clearAll')}
            </button>
          )}
        </div>
      </div>

      {localSkillIds.length === 0 && (
        <div className="rounded-xl border border-border/60 bg-muted/30 px-3 py-2 text-xs text-muted-foreground leading-relaxed">
          {tPanel('skillsZone.emptyExplanation')}
        </div>
      )}

      <div className="space-y-6 max-h-[400px] overflow-y-auto pr-1">
        <CoreSkillsZone
          filteredSkills={filteredSkills}
          localSkillIds={localSkillIds}
          localSkillConfigs={localSkillConfigs}
          isOwnSkill={isOwnSkill}
          toggleSkill={toggleSkill}
          toggleSkillCore={toggleSkillCore}
          onInstanceChange={handleInstanceChange}
          instancesBySkillName={instancesBySkillName}
          tPanel={tPanel}
        />
        <PeripheralSkillsZone
          filteredSkills={filteredSkills}
          localSkillIds={localSkillIds}
          localSkillConfigs={localSkillConfigs}
          isOwnSkill={isOwnSkill}
          toggleSkill={toggleSkill}
          toggleSkillCore={toggleSkillCore}
          onInstanceChange={handleInstanceChange}
          instancesBySkillName={instancesBySkillName}
          tPanel={tPanel}
        />
        <AvailableSkillsZone
          filteredSkills={filteredSkills}
          localSkillIds={localSkillIds}
          isOwnSkill={isOwnSkill}
          toggleSkill={toggleSkill}
          tPanel={tPanel}
        />
      </div>

      <AddMoreButton label={t('addMore')} onClick={() => onOpenSettingsSheet('skills')} />
    </div>
  );
};
