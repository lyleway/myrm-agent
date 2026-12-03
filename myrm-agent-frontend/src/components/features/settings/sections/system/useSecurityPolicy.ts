import { useState, useEffect, useLayoutEffect, useCallback, useRef } from 'react';
import { toast } from '@/lib/utils/toast';
import { getConfigSyncManager } from '@/services/config';
import useProviderStore from '@/store/useProviderStore';
import type { SingleModelSelection } from '@/store/config/providerTypes';
import type {
  PermissionAction,
  PermissionRuleConfig,
  SecurityConfigValue,
  PathPolicyConfig,
} from '@/services/config/types';
import { flattenPermissions, buildPermissions, DEFAULT_CONFIG, deriveCapabilityMatrix } from './securityPolicyUtils';
import { useManagedPolicyEffective } from '@/hooks/useManagedPolicyEffective';
import { useStoredConfig } from '@/hooks/settings/useStoredConfig';
import { useCapabilityRulesPolicy } from './useCapabilityRulesPolicy';
import { useNetworkCommandPolicy } from './useNetworkCommandPolicy';
import type { SecuritySaveOverrides } from './securityProfileUtils';
import { useSecurityProfileApply } from './useSecurityProfileApply';

const syncManager = getConfigSyncManager();

export function useSecurityPolicy(t: (key: string, fallback?: Record<string, string>) => string) {
  const [timeout, setTimeout] = useState(DEFAULT_CONFIG.approvalTimeoutSeconds);
  const [timeoutBehavior, setTimeoutBehavior] = useState<'deny' | 'allow'>('deny');
  const [allowedRoots, setAllowedRoots] = useState<string[]>([]);
  const [injectionPolicy, setInjectionPolicy] = useState<'log_only' | 'fail_closed'>('log_only');
  const [planConfirmEnabled, setPlanConfirmEnabled] = useState(false);
  const [yoloModeEnabled, setYoloModeEnabled] = useState(false);
  const [autoReviewEnabled, setAutoReviewEnabled] = useState(true);
  const [autoReviewModel, setAutoReviewModel] = useState<SingleModelSelection | null>(null);
  const [loaded, setLoaded] = useState(false);

  const {
    policy: managedPolicyEffective,
    active: managedPolicyActive,
    loaded: managedPolicyLoaded,
  } = useManagedPolicyEffective();
  const managedDisableYolo = Boolean(managedPolicyEffective.disableYolo);
  const managedDisableAllowAlways = Boolean(managedPolicyEffective.disableAllowAlways);

  const { providers, getEnabledModels } = useProviderStore();
  const enabledModels = getEnabledModels();

  const stateRef = useRef({
    rules: [] as PermissionRuleConfig[],
    capabilityMatrix: {} as Record<string, PermissionAction>,
    timeout,
    timeoutBehavior,
    allowedRoots,
    networkAllowlist: [] as string[],
    networkBlocklist: [] as string[],
    commandDenylist: [] as string[],
    domainHitlEnabled: true,
    injectionPolicy,
    planConfirmEnabled,
    yoloModeEnabled,
    autoReviewEnabled,
    autoReviewModel,
  });

  const save = useCallback((overrides: SecuritySaveOverrides = {}) => {
    const s = stateRef.current;
    const value: SecurityConfigValue = {
      permissions: buildPermissions(overrides.rules ?? s.rules),
      capabilityMatrix: overrides.capabilityMatrix ?? s.capabilityMatrix,
      approvalTimeoutSeconds: overrides.timeout ?? s.timeout,
      approvalTimeoutBehavior: overrides.behavior ?? s.timeoutBehavior,
      pathPolicy:
        'pathPolicy' in overrides
          ? overrides.pathPolicy
          : s.allowedRoots.length > 0
            ? { allowedRoots: s.allowedRoots }
            : undefined,
      networkAllowlist: overrides.domains ?? s.networkAllowlist,
      networkBlocklist: overrides.blockedDomains ?? s.networkBlocklist,
      commandDenylist: overrides.cmdDenylist ?? s.commandDenylist,
      domainHitlEnabled: overrides.hitl ?? s.domainHitlEnabled,
      injectionPolicy: overrides.injection ?? s.injectionPolicy,
      planConfirmEnabled: overrides.planConfirm ?? s.planConfirmEnabled,
      yoloModeEnabled: overrides.yoloMode ?? s.yoloModeEnabled,
      autoReviewEnabled: overrides.autoReview ?? s.autoReviewEnabled,
      autoReviewModel:
        'autoReviewModelStr' in overrides
          ? overrides.autoReviewModelStr || undefined
          : s.autoReviewModel
            ? `${s.autoReviewModel.providerId}/${s.autoReviewModel.model}`
            : undefined,
    };
    syncManager.set('securityConfig', value);
  }, []);

  const capabilityRules = useCapabilityRulesPolicy({ onSave: save, t });
  const networkCommand = useNetworkCommandPolicy({ onSave: save, t });

  // `save` runs from event handlers, which only fire after the commit that rendered these values.
  useLayoutEffect(() => {
    stateRef.current = {
      rules: capabilityRules.rules,
      capabilityMatrix: capabilityRules.capabilityMatrix,
      timeout,
      timeoutBehavior,
      allowedRoots,
      networkAllowlist: networkCommand.networkAllowlist,
      networkBlocklist: networkCommand.networkBlocklist,
      commandDenylist: networkCommand.commandDenylist,
      domainHitlEnabled: networkCommand.domainHitlEnabled,
      injectionPolicy,
      planConfirmEnabled,
      yoloModeEnabled,
      autoReviewEnabled,
      autoReviewModel,
    };
  });

  // The form starts from the stored policy and stays unloaded until the manager knows it: an edit made on the defaults
  // would be saved over the stored rules, allowlists, trusted roots and injection policy. The stored value is applied in
  // the render in which it becomes known (the form state is this component's own, so React re-renders at once), which
  // keeps the defaults from ever being shown and needs no effect.
  const stored = useStoredConfig('securityConfig');
  const [appliedStored, setAppliedStored] = useState<typeof stored>(undefined);
  const { setRules, setCapabilityMatrix } = capabilityRules;
  const { setNetworkAllowlist, setNetworkBlocklist, setCommandDenylist, setDomainHitlEnabled } = networkCommand;
  if (stored !== undefined && stored !== appliedStored) {
    setAppliedStored(stored);
    if (stored) {
      const flattened = flattenPermissions(stored.permissions ?? DEFAULT_CONFIG.permissions);
      setRules(flattened);
      setCapabilityMatrix(deriveCapabilityMatrix(stored.capabilityMatrix, flattened));
      setTimeout(stored.approvalTimeoutSeconds);
      setTimeoutBehavior(stored.approvalTimeoutBehavior ?? 'deny');
      setAllowedRoots(stored.pathPolicy?.allowedRoots ?? []);
      setNetworkAllowlist(stored.networkAllowlist ?? []);
      setNetworkBlocklist(stored.networkBlocklist ?? []);
      setCommandDenylist(stored.commandDenylist ?? []);
      setDomainHitlEnabled(stored.domainHitlEnabled ?? false);
      setInjectionPolicy(stored.injectionPolicy ?? 'log_only');
      setPlanConfirmEnabled(stored.planConfirmEnabled ?? false);
      setYoloModeEnabled(stored.yoloModeEnabled ?? false);
      setAutoReviewEnabled(stored.autoReviewEnabled ?? true);
      if (stored.autoReviewModel) {
        const parts = stored.autoReviewModel.split('/');
        if (parts.length === 2) {
          setAutoReviewModel({ providerId: parts[0], model: parts[1] });
        } else {
          const found = enabledModels.find((m) => m.model === stored.autoReviewModel);
          if (found) {
            setAutoReviewModel({ providerId: found.providerId, model: found.model });
          }
        }
      }
    } else {
      const defaultRules = flattenPermissions(DEFAULT_CONFIG.permissions);
      setRules(defaultRules);
      setCapabilityMatrix(deriveCapabilityMatrix(undefined, defaultRules));
    }
    setLoaded(true);
  }

  useEffect(() => {
    const syncYoloFromConfig = () => {
      const config = syncManager.get('securityConfig');
      setYoloModeEnabled(config?.yoloModeEnabled ?? false);
    };
    syncYoloFromConfig();
    return syncManager.subscribe('securityConfig', syncYoloFromConfig);
  }, []);

  const savePathPolicy = useCallback(
    (roots: string[]) => {
      const pp: PathPolicyConfig | undefined = roots.length > 0 ? { allowedRoots: roots } : undefined;
      save({ pathPolicy: pp });
      toast.success(t('pathPolicySaved'));
    },
    [save, t],
  );

  const handleAddRoot = useCallback(
    (path: string) => {
      if (allowedRoots.includes(path)) {
        return;
      }
      const next = [...allowedRoots, path];
      setAllowedRoots(next);
      savePathPolicy(next);
    },
    [allowedRoots, savePathPolicy],
  );

  const handleRemoveRoot = useCallback(
    (idx: number) => {
      const next = allowedRoots.filter((_, i) => i !== idx);
      setAllowedRoots(next);
      savePathPolicy(next);
    },
    [allowedRoots, savePathPolicy],
  );

  const handleTimeoutChange = useCallback(
    (val: string) => {
      const n = Math.max(10, Math.min(600, Number(val) || 120));
      setTimeout(n);
      save({ timeout: n });
    },
    [save],
  );

  const handleTimeoutBehaviorChange = useCallback(
    (val: 'deny' | 'allow') => {
      setTimeoutBehavior(val);
      save({ behavior: val });
    },
    [save],
  );

  const handleInjectionPolicyToggle = useCallback(
    (checked: boolean) => {
      const next = checked ? 'fail_closed' : 'log_only';
      setInjectionPolicy(next);
      save({ injection: next });
      toast.success(t('injectionPolicy.saved', { default: 'Prompt injection policy saved' }));
    },
    [save, t],
  );

  const handlePlanConfirmToggle = useCallback(
    (checked: boolean) => {
      setPlanConfirmEnabled(checked);
      save({ planConfirm: checked });
      toast.success(t('planReview.saved', { default: 'Plan review setting saved' }));
    },
    [save, t],
  );

  const handleYoloModeToggle = useCallback(
    (checked: boolean) => {
      if (checked && managedDisableYolo) {
        toast.error(
          t('managedPolicy.yoloLocked', {
            default: 'YOLO mode is disabled by your organization policy.',
          }),
        );
        return;
      }
      setYoloModeEnabled(checked);
      if (checked && planConfirmEnabled) {
        setPlanConfirmEnabled(false);
        save({ yoloMode: checked, planConfirm: false });
      } else {
        save({ yoloMode: checked });
      }
      toast.success(t('yoloMode.saved', { default: 'YOLO mode setting saved' }));
    },
    [save, t, planConfirmEnabled, managedDisableYolo],
  );

  const handleAutoReviewToggle = useCallback(
    (checked: boolean) => {
      setAutoReviewEnabled(checked);
      save({ autoReview: checked });
      toast.success(t('autoReview.saved', { default: 'Smart Intent Guard setting saved' }));
    },
    [save, t],
  );

  const handleAutoReviewModelChange = useCallback(
    (selection: SingleModelSelection | null) => {
      setAutoReviewModel(selection);
      save({ autoReviewModelStr: selection ? `${selection.providerId}/${selection.model}` : null });
      toast.success(
        selection
          ? t('autoReview.modelSaved', { default: 'Smart Intent Guard model saved' })
          : t('autoReview.modelCleared', { default: 'Reviewer model cleared — using default model as fallback.' }),
      );
    },
    [save, t],
  );

  const { handleProfileSelect, handleNLApply } = useSecurityProfileApply({
    capabilityRules,
    networkCommand,
    save,
    t,
    form: {
      setAllowedRoots,
      setTimeoutSeconds: setTimeout,
      setTimeoutBehavior,
      setInjectionPolicy,
      setPlanConfirmEnabled,
      setYoloModeEnabled,
      setAutoReviewEnabled,
    },
  });

  return {
    rules: capabilityRules.rules,
    timeout,
    timeoutBehavior,
    allowedRoots,
    networkAllowlist: networkCommand.networkAllowlist,
    networkBlocklist: networkCommand.networkBlocklist,
    commandDenylist: networkCommand.commandDenylist,
    domainHitlEnabled: networkCommand.domainHitlEnabled,
    injectionPolicy,
    planConfirmEnabled,
    yoloModeEnabled,
    autoReviewEnabled,
    autoReviewModel,
    loaded,
    managedPolicyLoaded,
    managedPolicyActive,
    managedDisableYolo,
    managedDisableAllowAlways,
    managedPolicyEffective,
    providers,
    enabledModels,
    handleAddRoot,
    handleRemoveRoot,
    handleTimeoutChange,
    handleTimeoutBehaviorChange,
    handleAddRule: capabilityRules.handleAddRule,
    handleRemoveRule: capabilityRules.handleRemoveRule,
    handleRuleChange: capabilityRules.handleRuleChange,
    handleAddDomain: networkCommand.handleAddDomain,
    handleRemoveDomain: networkCommand.handleRemoveDomain,
    handleAddBlockedDomain: networkCommand.handleAddBlockedDomain,
    handleRemoveBlockedDomain: networkCommand.handleRemoveBlockedDomain,
    handleAddCommandPattern: networkCommand.handleAddCommandPattern,
    handleRemoveCommandPattern: networkCommand.handleRemoveCommandPattern,
    handleDomainHitlToggle: networkCommand.handleDomainHitlToggle,
    handleInjectionPolicyToggle,
    handlePlanConfirmToggle,
    handleYoloModeToggle,
    handleAutoReviewToggle,
    handleAutoReviewModelChange,
    handleProfileSelect,
    handleNLApply,
    capabilityMatrix: capabilityRules.capabilityMatrix,
    handleCapabilityChange: capabilityRules.handleCapabilityChange,
    handleCapabilityPresetApply: capabilityRules.handleCapabilityPresetApply,
  };
}
