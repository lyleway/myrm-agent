/**
 * [INPUT]
 * - ./securityProfileUtils::parseProfileConfig, parseNLGeneratedConfig (POS: what a profile or a generated policy carries)
 * - ./useCapabilityRulesPolicy, ./useNetworkCommandPolicy (POS: the rule and list state a policy is applied to)
 *
 * [OUTPUT]
 * - useSecurityProfileApply: `handleProfileSelect` and `handleNLApply`, which put a chosen profile or a generated policy on the form and save it
 *
 * [POS]
 * Applies a whole policy at once. A profile replaces the trusted roots; a generated policy changes only what it carries,
 * so the roots and lists it does not name stay as they are, on screen and in the saved policy alike.
 */
import { useCallback, type Dispatch, type SetStateAction } from 'react';
import { toast } from '@/lib/utils/toast';
import { parseNLGeneratedConfig, parseProfileConfig, type SecuritySaveOverrides } from './securityProfileUtils';
import type { useCapabilityRulesPolicy } from './useCapabilityRulesPolicy';
import type { useNetworkCommandPolicy } from './useNetworkCommandPolicy';

/** The form state a policy is applied to; every setter is a stable `useState` setter. */
export interface SecurityFormSetters {
  setAllowedRoots: Dispatch<SetStateAction<string[]>>;
  setTimeoutSeconds: Dispatch<SetStateAction<number>>;
  setTimeoutBehavior: Dispatch<SetStateAction<'deny' | 'allow'>>;
  setInjectionPolicy: Dispatch<SetStateAction<'log_only' | 'fail_closed'>>;
  setPlanConfirmEnabled: Dispatch<SetStateAction<boolean>>;
  setYoloModeEnabled: Dispatch<SetStateAction<boolean>>;
  setAutoReviewEnabled: Dispatch<SetStateAction<boolean>>;
}

interface UseSecurityProfileApplyOptions {
  capabilityRules: ReturnType<typeof useCapabilityRulesPolicy>;
  networkCommand: ReturnType<typeof useNetworkCommandPolicy>;
  save: (overrides: SecuritySaveOverrides) => void;
  t: (key: string, fallback?: Record<string, string>) => string;
  form: SecurityFormSetters;
}

export function useSecurityProfileApply({
  capabilityRules,
  networkCommand,
  save,
  t,
  form,
}: UseSecurityProfileApplyOptions) {
  const {
    setAllowedRoots,
    setTimeoutSeconds,
    setTimeoutBehavior,
    setInjectionPolicy,
    setPlanConfirmEnabled,
    setYoloModeEnabled,
    setAutoReviewEnabled,
  } = form;

  const handleProfileSelect = useCallback(
    (profile: { configJson: Record<string, unknown> }) => {
      const parsed = parseProfileConfig(profile.configJson);

      if (parsed.rules && parsed.derivedMatrix) {
        capabilityRules.setRules(parsed.rules);
        capabilityRules.setCapabilityMatrix(parsed.derivedMatrix);
      }
      setAllowedRoots(parsed.roots);
      if (parsed.timeout !== undefined) {
        setTimeoutSeconds(parsed.timeout);
      }
      if (parsed.behavior) {
        setTimeoutBehavior(parsed.behavior);
      }
      if (parsed.domains) {
        networkCommand.setNetworkAllowlist(parsed.domains);
      }
      if (parsed.blockedDomains) {
        networkCommand.setNetworkBlocklist(parsed.blockedDomains);
      }
      if (parsed.cmdDenylist) {
        networkCommand.setCommandDenylist(parsed.cmdDenylist);
      }
      if (parsed.hitl !== undefined) {
        networkCommand.setDomainHitlEnabled(parsed.hitl);
      }
      if (parsed.injection !== undefined) {
        setInjectionPolicy(parsed.injection);
      }
      if (parsed.planConfirm !== undefined) {
        setPlanConfirmEnabled(parsed.planConfirm);
      }
      if (parsed.yoloMode !== undefined) {
        setYoloModeEnabled(parsed.yoloMode);
      }
      if (parsed.autoReview !== undefined) {
        setAutoReviewEnabled(parsed.autoReview);
      }

      save({
        rules: parsed.rules,
        capabilityMatrix: parsed.capabilityMatrix,
        pathPolicy: parsed.roots.length > 0 ? { allowedRoots: parsed.roots } : undefined,
        timeout: parsed.timeout,
        behavior: parsed.behavior,
        domains: parsed.domains,
        blockedDomains: parsed.blockedDomains,
        cmdDenylist: parsed.cmdDenylist,
        hitl: parsed.hitl,
        injection: parsed.injection,
        planConfirm: parsed.planConfirm,
        yoloMode: parsed.yoloMode,
        autoReview: parsed.autoReview,
      });

      toast.success(t('profile.loaded'));
    },
    [
      capabilityRules,
      networkCommand,
      save,
      t,
      setAllowedRoots,
      setTimeoutSeconds,
      setTimeoutBehavior,
      setInjectionPolicy,
      setPlanConfirmEnabled,
      setYoloModeEnabled,
      setAutoReviewEnabled,
    ],
  );

  const handleNLApply = useCallback(
    (generated: Record<string, unknown>) => {
      const parsed = parseNLGeneratedConfig(generated);

      if (parsed.rules) {
        capabilityRules.setRules(parsed.rules);
      }
      if (parsed.roots) {
        setAllowedRoots(parsed.roots);
      }
      if (parsed.domains) {
        networkCommand.setNetworkAllowlist(parsed.domains);
      }
      if (parsed.blockedDomains) {
        networkCommand.setNetworkBlocklist(parsed.blockedDomains);
      }
      if (parsed.cmdDenylist) {
        networkCommand.setCommandDenylist(parsed.cmdDenylist);
      }
      if (parsed.hitl !== undefined) {
        networkCommand.setDomainHitlEnabled(parsed.hitl);
      }
      if (parsed.planConfirm !== undefined) {
        setPlanConfirmEnabled(parsed.planConfirm);
      }

      const overrides: SecuritySaveOverrides = {
        rules: parsed.rules,
        domains: parsed.domains,
        blockedDomains: parsed.blockedDomains,
        cmdDenylist: parsed.cmdDenylist,
        hitl: parsed.hitl,
        planConfirm: parsed.planConfirm,
      };
      // The key itself means "replace the saved roots", so it is set only for a policy that names roots.
      if (parsed.roots) {
        overrides.pathPolicy = { allowedRoots: parsed.roots };
      }
      save(overrides);
    },
    [capabilityRules, networkCommand, save, setAllowedRoots, setPlanConfirmEnabled],
  );

  return { handleProfileSelect, handleNLApply };
}
