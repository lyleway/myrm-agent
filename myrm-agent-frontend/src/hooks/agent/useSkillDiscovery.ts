/**
 * 技能发现 Hook
 *
 * 封装搜索、浏览推荐货架、预览和安装外部技能的逻辑。
 */

import { useState, useCallback, useRef, useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { ApiError } from '@/lib/api';
import type { DiscoverySearchResult, DiscoveryPreviewResponse, DiscoveryInstallResponse } from '@/services/skill';
import {
  searchDiscoverySkills,
  listRecommendedSkills,
  previewDiscoverySkill,
  installDiscoverySkill,
  updateDiscoverySkill,
  uninstallDiscoverySkill,
} from '@/services/skill';

interface UseSkillDiscoveryOptions {
  userId?: string;
  agentId?: string;
  mountToAgent?: boolean;
  packageType?: 'all' | 'skill' | 'agent_plugin';
}

interface UseSkillDiscoveryReturn {
  results: DiscoverySearchResult[];
  /** True while `results` holds the recommended shelf instead of search results. */
  showingRecommended: boolean;
  isSearching: boolean;
  isInstalling: string | null;
  isPreviewing: string | null;
  previewResult: DiscoveryPreviewResponse | null;
  searchError: string | null;
  installError: string | null;
  installSuccess: string | null;
  search: (query: string, packageTypeOverride?: 'all' | 'skill' | 'agent_plugin') => Promise<void>;
  /** Load the recommended shelf into `results`; a failure leaves them empty. */
  browse: () => Promise<void>;
  preview: (skillId: string, source: string) => Promise<DiscoveryPreviewResponse | null>;
  install: (skillId: string, source: string) => Promise<DiscoveryInstallResponse | null>;
  update: (skillName: string, skillId: string, source: string) => Promise<DiscoveryInstallResponse | null>;
  uninstall: (skillId: string, force?: boolean) => Promise<boolean>;
  isUninstalling: string | null;
  clearResults: () => void;
  clearPreview: () => void;
}

export function useSkillDiscovery(options?: UseSkillDiscoveryOptions): UseSkillDiscoveryReturn {
  // Callbacks depend on the individual options, so the compiler infers the same dependencies as written.
  const { userId, agentId, mountToAgent, packageType } = options ?? {};
  // Wording shown when a failure arrives without a message of its own.
  const t = useTranslations('settings.skills.discover');
  const [results, setResults] = useState<DiscoverySearchResult[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [isInstalling, setIsInstalling] = useState<string | null>(null);
  const [isPreviewing, setIsPreviewing] = useState<string | null>(null);
  const [previewResult, setPreviewResult] = useState<DiscoveryPreviewResponse | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [installError, setInstallError] = useState<string | null>(null);
  const [installSuccess, setInstallSuccess] = useState<string | null>(null);
  const [showingRecommended, setShowingRecommended] = useState(false);
  // Search and browse both fill `results`; only the newest request may write, so a slow answer to an
  // older one cannot replace what the user is looking at. The ref mirrors the state for callbacks that
  // must read it without being recreated.
  const latestListingRef = useRef(0);
  const showingRecommendedRef = useRef(false);

  const markShelf = useCallback((value: boolean) => {
    showingRecommendedRef.current = value;
    setShowingRecommended(value);
  }, []);

  const search = useCallback(
    async (query: string, packageTypeOverride?: 'all' | 'skill' | 'agent_plugin') => {
      const requestId = ++latestListingRef.current;
      if (showingRecommendedRef.current) {
        // The shelf is not an answer to this query; do not leave it under the new search.
        markShelf(false);
        setResults([]);
      }

      setIsSearching(true);
      setSearchError(null);
      setInstallError(null);
      setInstallSuccess(null);

      try {
        const pkgType = packageTypeOverride ?? packageType ?? 'all';
        const response = await searchDiscoverySkills(query, 30, userId, pkgType);
        if (requestId === latestListingRef.current) {
          setResults(response.results);
        }
      } catch (error) {
        if (requestId === latestListingRef.current) {
          setSearchError(error instanceof Error ? error.message : t('searchFailed'));
          setResults([]);
        }
      } finally {
        if (requestId === latestListingRef.current) {
          setIsSearching(false);
        }
      }
    },
    [userId, packageType, markShelf, t],
  );

  const browse = useCallback(async () => {
    const requestId = ++latestListingRef.current;
    setIsSearching(true);
    setSearchError(null);
    setInstallError(null);
    setInstallSuccess(null);

    try {
      const response = await listRecommendedSkills();
      if (requestId === latestListingRef.current) {
        setResults(response.results);
        markShelf(response.results.length > 0);
      }
    } catch (error) {
      if (requestId === latestListingRef.current) {
        // The shelf is optional: the tab falls back to its empty state and search keeps working.
        console.error('Failed to load recommended skills:', error);
        setResults([]);
        markShelf(false);
      }
    } finally {
      if (requestId === latestListingRef.current) {
        setIsSearching(false);
      }
    }
  }, [markShelf]);

  const preview = useCallback(
    async (skillId: string, source: string): Promise<DiscoveryPreviewResponse | null> => {
      setIsPreviewing(skillId);
      setPreviewResult(null);

      try {
        const result = await previewDiscoverySkill(skillId, source);
        setPreviewResult(result);
        return result;
      } catch (error) {
        setInstallError(error instanceof Error ? error.message : t('previewFailed'));
        return null;
      } finally {
        setIsPreviewing(null);
      }
    },
    [t],
  );

  const install = useCallback(
    async (skillId: string, source: string): Promise<DiscoveryInstallResponse | null> => {
      setIsInstalling(skillId);
      setInstallError(null);
      setInstallSuccess(null);

      try {
        const response = await installDiscoverySkill(skillId, source, { agentId, mountToAgent });
        if (response.success) {
          setInstallSuccess(response.skill_name);
          setResults((prev) =>
            prev.map((r) =>
              r.id === skillId && r.source === source
                ? {
                    ...r,
                    installed_version: response.version || r.version || '1.0.0',
                    installed_skill_id: response.skill_id,
                  }
                : r,
            ),
          );
          return response;
        }
        setInstallError(response.error || t('installFailed'));
        return null;
      } catch (error) {
        setInstallError(error instanceof Error ? error.message : t('installFailed'));
        return null;
      } finally {
        setIsInstalling(null);
      }
    },
    [agentId, mountToAgent, t],
  );

  const update = useCallback(
    async (skillName: string, skillId: string, source: string): Promise<DiscoveryInstallResponse | null> => {
      setIsInstalling(skillId);
      setInstallError(null);
      setInstallSuccess(null);

      try {
        const response = await updateDiscoverySkill(skillName, skillId, source);
        if (response.success) {
          setInstallSuccess(response.skill_name);
          setResults((prev) =>
            prev.map((r) =>
              r.id === skillId && r.source === source
                ? {
                    ...r,
                    installed_version: response.version || r.version || r.installed_version || '1.0.0',
                    installed_skill_id: response.skill_id || r.installed_skill_id,
                    upgrade_available: false,
                  }
                : r,
            ),
          );
          return response;
        }
        setInstallError(response.error || t('updateFailed'));
        return null;
      } catch (error) {
        setInstallError(error instanceof Error ? error.message : t('updateFailed'));
        return null;
      } finally {
        setIsInstalling(null);
      }
    },
    [t],
  );

  const [isUninstalling, setIsUninstalling] = useState<string | null>(null);

  const uninstall = useCallback(
    async (skillId: string, force: boolean = false): Promise<boolean> => {
      setIsUninstalling(skillId);
      setInstallError(null);

      try {
        const response = await uninstallDiscoverySkill(skillId, force);
        if (response.success) {
          // A search result of a skill that is gone drops out of the list; a shelf entry stays, installable again.
          const keepEntries = showingRecommendedRef.current;
          setResults((prev) =>
            keepEntries
              ? prev.map((r) =>
                  r.installed_skill_id === skillId ? { ...r, installed_version: null, installed_skill_id: null } : r,
                )
              : prev.filter((r) => (r.installed_skill_id ?? '') !== skillId),
          );
          return true;
        }
        setInstallError(response.error || t('uninstallFailed'));
        return false;
      } catch (error) {
        // Dependency guard rejects with 409 DEPENDENTS_EXIST; surface it so the
        // caller can offer a force-uninstall confirmation.
        if (error instanceof ApiError && error.code === 409) {
          throw error;
        }
        setInstallError(error instanceof Error ? error.message : t('uninstallFailed'));
        return false;
      } finally {
        setIsUninstalling(null);
      }
    },
    [t],
  );

  const clearResults = useCallback(() => {
    // A request still in flight must not bring the cleared results back.
    latestListingRef.current += 1;
    setResults([]);
    markShelf(false);
    setIsSearching(false);
    setSearchError(null);
    setInstallError(null);
    setInstallSuccess(null);
  }, [markShelf]);

  const clearPreview = useCallback(() => {
    setPreviewResult(null);
  }, []);

  useEffect(() => {
    const handleSkillPoolUpdated = (event: Event) => {
      const customEvent = event as CustomEvent<{ action?: string; skill_id?: string; uninstalled_skills?: string[] }>;
      const detail = customEvent.detail;
      if (!detail) {
        return;
      }

      if (detail.action === 'uninstall') {
        const uninstalled = new Set([detail.skill_id, ...(detail.uninstalled_skills ?? [])].filter(Boolean));

        setResults((prev) =>
          prev.map((r) => {
            if (
              (r.installed_skill_id && uninstalled.has(r.installed_skill_id)) ||
              uninstalled.has(r.id) ||
              uninstalled.has(r.name)
            ) {
              return {
                ...r,
                installed_version: null,
                installed_skill_id: null,
              };
            }
            return r;
          }),
        );
      } else if (detail.action === 'install') {
        if (detail.skill_id) {
          setResults((prev) =>
            prev.map((r) => {
              if (r.id === detail.skill_id || r.name === detail.skill_id) {
                return {
                  ...r,
                  installed_skill_id: detail.skill_id,
                  installed_version: r.version || '1.0.0',
                };
              }
              return r;
            }),
          );
        }
      }
    };

    window.addEventListener('skill_pool_updated', handleSkillPoolUpdated);
    return () => {
      window.removeEventListener('skill_pool_updated', handleSkillPoolUpdated);
    };
  }, []);

  return {
    results,
    showingRecommended,
    isSearching,
    isInstalling,
    isPreviewing,
    previewResult,
    searchError,
    installError,
    installSuccess,
    search,
    browse,
    preview,
    install,
    update,
    uninstall,
    isUninstalling,
    clearResults,
    clearPreview,
  };
}
