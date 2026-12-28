/**
 * [INPUT]
 * GET /api/v1/browser/domain-skills — list the builtin domain skills
 *
 * [OUTPUT]
 * DomainSkillsCard: read-only list of the builtin domain skills for system settings
 *
 * [POS]
 * Shows each builtin skill with its domains and tool count. Skills are defined in code, so the card offers
 * refresh only.
 */

'use client';

import { memo, useState, useEffect, useCallback } from 'react';
import { useTranslations } from 'next-intl';
import { IconTerminal, IconRefresh } from '@/components/features/icons/PremiumIcons';
import { cn } from '@/lib/utils/classnameUtils';
import { getBackendUrl } from '@/lib/utils/apiConfig';
import { getAuthHeaders } from '@/lib/utils/authHeaders';

interface DomainSkillInfo {
  id: string;
  name: string;
  domains: string[];
  python_tools: Record<string, unknown>;
}

const DomainSkillsCard = memo(() => {
  const t = useTranslations('settings.domainSkills');
  const [skills, setSkills] = useState<DomainSkillInfo[]>([]);
  const [loading, setLoading] = useState(true);

  const fetchSkills = useCallback(async () => {
    try {
      const resp = await fetch(`${getBackendUrl()}/api/v1/browser/domain-skills`, {
        headers: getAuthHeaders(),
      });
      if (resp.ok) {
        setSkills(await resp.json());
      }
    } catch {
      /* server may be offline */
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchSkills();
  }, [fetchSkills]);

  return (
    <div className="rounded-xl border border-border/50 bg-card/60 p-4 space-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <IconTerminal className="w-4 h-4 text-emerald-500" />
          <div>
            <h4 className="text-sm font-medium text-foreground">{t('title')}</h4>
            <p className="text-xs text-muted-foreground">{t('description')}</p>
          </div>
        </div>
        <button
          onClick={() => {
            setLoading(true);
            void fetchSkills();
          }}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <IconRefresh className={cn('w-3.5 h-3.5', loading && 'animate-spin')} />
        </button>
      </div>

      {loading ? (
        <div className="text-xs text-muted-foreground py-4 text-center">{t('loading')}</div>
      ) : skills.length === 0 ? (
        <div className="text-xs text-muted-foreground py-4 text-center">{t('empty')}</div>
      ) : (
        <div className="space-y-1.5 max-h-64 overflow-y-auto">
          {skills.map((skill) => (
            <div
              key={skill.id}
              className="px-3 py-2 rounded-lg bg-muted/30 hover:bg-muted/50 transition-colors"
            >
              <div className="flex items-center gap-2">
                <span className="text-xs font-medium text-foreground truncate">{skill.name}</span>
                <span className="text-[10px] text-muted-foreground">
                  {t('tools', { count: Object.keys(skill.python_tools).length })}
                </span>
              </div>
              <div className="mt-0.5">
                <span className="text-[10px] text-muted-foreground">
                  {t('domains')}: {skill.domains.slice(0, 3).join(', ')}
                  {skill.domains.length > 3 && ` +${skill.domains.length - 3}`}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
});

DomainSkillsCard.displayName = 'DomainSkillsCard';

export default DomainSkillsCard;
