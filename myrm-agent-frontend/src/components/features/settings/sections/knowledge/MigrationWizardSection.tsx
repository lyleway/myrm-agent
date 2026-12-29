'use client';

/**
 * [INPUT]
 * ./useMigrationScan (POS: scan and ZIP upload of the sources to import from)
 * ./useMigrationDeepLink (POS: ?source= auto-preview)
 * @/services/migrationDiscovery (POS: external assistant auto-discovery client)
 * @/services/memory/archive (POS: memory import dry-run / confirm / rollback client)
 * @/services/memory/migratedConfigReload (POS: refreshes the cached settings rows the import and its rollback write)
 *
 * [OUTPUT]
 * MigrationWizardSection: discover → preview → import; honors ?source= deep link auto-preview.
 *
 * [POS]
 * Settings sub-tab under Memory Center. Three-deployment parity.
 * Implements a 3-step wizard: scan/upload → dry-run preview → confirm import.
 * Local/Tauri uses filesystem scan; Cloud shows ZIP upload UI.
 * When URL contains ?source=<id>, auto-starts preview after scan for that source.
 */

import { memo, useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'use-intl';
import { toast } from 'sonner';

import {
  resolveMigrationImportSource,
  importMigrationSecrets,
  invalidateDiscoveryCache,
  PASTED_MEMORY_COMPETITOR_ID,
  PASTED_MEMORY_IMPORT_SOURCE,
  type ExternalSource,
  type SecretsImportResponse,
} from '@/services/migrationDiscovery';
import {
  confirmImportMemories,
  dryRunImportMemories,
  rollbackMemoryImport,
  type MemoryImportConfirmResponse,
  type MemoryImportDryRunResponse,
  type MemoryImportPendingSkill,
} from '@/services/memory/archive';
import { reloadMigratedConfigs } from '@/services/memory/migratedConfigReload';
import { clearMigrationReadinessAnchor, type MigrationWorkspaceBindCandidate } from '@/lib/migrationChatHandoff';
import { submitSkillMigration, type SkillMigrationSubmitResponse } from '@/services/skill/migration';
import { chooseAction } from '@/lib/app-dialog';

import useAgentStore from '@/store/useAgentStore';

import { PreviewStep } from './memory-migration-wizard/PreviewStep';
import { ResultStep } from './memory-migration-wizard/ResultStep';
import { ScanStep } from './memory-migration-wizard/ScanStep';
import type { WizardStep } from './memory-migration-wizard/wizardShared';
import { useMigrationDeepLink } from './useMigrationDeepLink';
import { useMigrationScan } from './useMigrationScan';

interface MigrationWizardSectionProps {
  onMigrationComplete?: () => void;
}

const MigrationWizardSection = memo(({ onMigrationComplete }: MigrationWizardSectionProps) => {
  const t = useTranslations('memory.migrationWizard');
  const { discovery, scanning, uploading, handleScan, handleUpload } = useMigrationScan(t);

  const [step, setStep] = useState<WizardStep>('scan');
  const [selectedSource, setSelectedSource] = useState<ExternalSource | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [dryRunResult, setDryRunResult] = useState<MemoryImportDryRunResponse | null>(null);
  const [importSecrets, setImportSecrets] = useState(false);
  const [importSessions, setImportSessions] = useState(true);
  const [includeEpisodic, setIncludeEpisodic] = useState(false);
  const [targetAgentId, setTargetAgentId] = useState<string | null>(null);

  const agents = useAgentStore((state) => state.agents);
  const fetchAgents = useAgentStore((state) => state.fetchAgents);

  const [importing, setImporting] = useState(false);
  const [importResult, setImportResult] = useState<MemoryImportConfirmResponse | null>(null);
  const [skillSubmitResult, setSkillSubmitResult] = useState<SkillMigrationSubmitResponse | null>(null);
  const [skillSubmitFailed, setSkillSubmitFailed] = useState(false);
  const [secretsImport, setSecretsImport] = useState<SecretsImportResponse | null>(null);
  const [rollingBack, setRollingBack] = useState(false);
  const [retryingSkills, setRetryingSkills] = useState(false);
  const [workspaceBindCandidates, setWorkspaceBindCandidates] = useState<MigrationWorkspaceBindCandidate[]>([]);
  const [pasteText, setPasteText] = useState('');
  const [pasteModelExtraction, setPasteModelExtraction] = useState(false);
  const [pasting, setPasting] = useState(false);

  useEffect(() => {
    void handleScan();
    void fetchAgents(true);
  }, [handleScan, fetchAgents]);

  const handlePreview = useCallback(
    async (source: ExternalSource): Promise<boolean> => {
      setSelectedSource(source);
      setPreviewing(true);
      setImportSecrets(false);
      try {
        const payload = {
          competitor: source.competitor,
          root: source.root,
          files: source.files.map((f) => f.path),
        };
        const cloneFromAgentId = source.competitor === 'hermes' ? 'builtin-economy' : 'builtin-general';
        const result = await dryRunImportMemories(payload, resolveMigrationImportSource(source.competitor), {
          target_agent_id: targetAgentId,
          clone_from_agent_id: cloneFromAgentId,
          include_episodic:
            source.competitor === 'chatgpt' ||
            source.competitor === 'pi' ||
            (source.competitor === 'openclaw' && includeEpisodic),
          apply_global_instructions: true,
        });
        setDryRunResult(result);
        setWorkspaceBindCandidates(result.workspace_bind_candidates ?? []);
        setStep('preview');
        return true;
      } catch {
        toast.error(t('previewFailed'));
        return false;
      } finally {
        setPreviewing(false);
      }
    },
    [includeEpisodic, targetAgentId, t],
  );

  useMigrationDeepLink({ discovery, scanning, previewing, step, onPreview: handlePreview, t });

  const submitPendingSkills = useCallback(
    async (pendingSkills: MemoryImportPendingSkill[], bindAgentId: string | null | undefined) => {
      if (!selectedSource || pendingSkills.length === 0) {
        return;
      }
      const skillResult = await submitSkillMigration({
        source: selectedSource.competitor,
        skills: pendingSkills.map((skill) => ({ ...skill })),
        description: `Assistant import from ${selectedSource.competitor}`,
        target_agent_id: bindAgentId ?? null,
      });
      setSkillSubmitResult(skillResult);
      setSkillSubmitFailed(false);
    },
    [selectedSource],
  );

  const handlePastePreview = useCallback(async () => {
    const text = pasteText.trim();
    if (!text) {
      return;
    }
    setPasting(true);
    try {
      const result = await dryRunImportMemories(
        { _source: PASTED_MEMORY_IMPORT_SOURCE, text },
        PASTED_MEMORY_IMPORT_SOURCE,
        {
          target_agent_id: targetAgentId,
          clone_from_agent_id: 'builtin-general',
          include_episodic: false,
          apply_global_instructions: false,
        },
        pasteModelExtraction,
      );
      const pastedSource: ExternalSource = {
        competitor: PASTED_MEMORY_COMPETITOR_ID,
        root: '',
        confidence: 'high',
        files: [],
        memory_count_estimate: 0,
        skill_count: 0,
        has_api_keys: false,
        can_import_secrets: false,
      };
      setSelectedSource(pastedSource);
      setDryRunResult(result);
      setWorkspaceBindCandidates(result.workspace_bind_candidates ?? []);
      setStep('preview');
    } catch {
      toast.error(t('paste.previewFailed'));
    } finally {
      setPasting(false);
    }
  }, [pasteModelExtraction, pasteText, targetAgentId, t]);

  const handleConfirmImport = useCallback(async () => {
    if (!dryRunResult || !selectedSource) {
      return;
    }
    setImporting(true);
    setSkillSubmitFailed(false);
    setSecretsImport(null);
    try {
      const result = await confirmImportMemories(dryRunResult.dry_run_id, true, importSessions);
      setImportResult(result);
      setWorkspaceBindCandidates(result.workspace_bind_candidates ?? workspaceBindCandidates);

      const pendingSkills: MemoryImportPendingSkill[] = dryRunResult.pending_skills ?? [];
      if (pendingSkills.length > 0) {
        try {
          await submitPendingSkills(pendingSkills, result.target_agent_id ?? targetAgentId);
        } catch {
          setSkillSubmitFailed(true);
          setSkillSubmitResult(null);
          toast.warning(t('skillsSubmitFailed'));
        }
      } else {
        setSkillSubmitResult(null);
      }

      if (importSecrets && selectedSource.can_import_secrets) {
        try {
          const secretsResult = await importMigrationSecrets(selectedSource.competitor, selectedSource.root);
          setSecretsImport(secretsResult);
          if (secretsResult.imported_keys.length > 0) {
            toast.success(t('secretsImportSuccess', { count: secretsResult.imported_keys.length }));
          } else if (secretsResult.skipped_keys.length > 0) {
            toast.warning(t('secretsImportPartialSkip'));
          }
        } catch {
          toast.warning(t('secretsImportFailed'));
        }
      }

      await reloadMigratedConfigs();
      setStep('result');
      invalidateDiscoveryCache();
      onMigrationComplete?.();
    } catch {
      toast.error(t('importFailed'));
    } finally {
      setImporting(false);
    }
  }, [
    dryRunResult,
    importSecrets,
    importSessions,
    onMigrationComplete,
    selectedSource,
    submitPendingSkills,
    t,
    targetAgentId,
    workspaceBindCandidates,
  ]);

  const handleRetrySkillSubmit = useCallback(async () => {
    if (!dryRunResult || !importResult) {
      return;
    }
    const pendingSkills = dryRunResult.pending_skills ?? [];
    if (pendingSkills.length === 0) {
      return;
    }
    setRetryingSkills(true);
    try {
      await submitPendingSkills(pendingSkills, importResult.target_agent_id ?? targetAgentId);
      toast.success(t('result.skillsRetrySuccess'));
    } catch {
      setSkillSubmitFailed(true);
      toast.warning(t('skillsSubmitFailed'));
    } finally {
      setRetryingSkills(false);
    }
  }, [dryRunResult, importResult, submitPendingSkills, targetAgentId, t]);

  const handleRollback = useCallback(async () => {
    if (!importResult) {
      return;
    }
    let deleteImportedAgent = false;
    if (importResult.agent_created) {
      const choice = await chooseAction({
        variant: 'destructive',
        title: t('result.rollbackButton'),
        description: t('result.rollbackDeleteAgentConfirm'),
        choices: [
          { value: 'keep', label: t('result.rollbackKeepAgentAction') },
          { value: 'delete', label: t('result.rollbackDeleteAgentAction'), tone: 'destructive' },
        ],
      });
      // Dismissing the question stops the rollback: nothing is undone without an answer.
      if (choice === null) {
        return;
      }
      deleteImportedAgent = choice === 'delete';
    }
    setRollingBack(true);
    try {
      const rollbackResult = await rollbackMemoryImport(importResult.import_batch_id, {
        deleteImportedAgent,
      });
      if (rollbackResult.imported_agent_deleted) {
        toast.success(t('result.rollbackAgentDeleted'));
      } else if (rollbackResult.instructions_rolled_back) {
        toast.success(t('result.rollbackIncludesInstructions'));
      } else {
        toast.success(t('rollbackSuccess'));
      }
      clearMigrationReadinessAnchor();
      await reloadMigratedConfigs();
      setStep('scan');
      setDryRunResult(null);
      setImportResult(null);
      setSkillSubmitResult(null);
      setSkillSubmitFailed(false);
      setSecretsImport(null);
      void handleScan(true);
    } catch {
      toast.error(t('rollbackFailed'));
    } finally {
      setRollingBack(false);
    }
  }, [importResult, handleScan, t]);

  const handleBackToScan = useCallback(() => {
    clearMigrationReadinessAnchor();
    setStep('scan');
    setDryRunResult(null);
    setSelectedSource(null);
    setSkillSubmitResult(null);
    setSkillSubmitFailed(false);
    setSecretsImport(null);
    setImportSecrets(false);
  }, []);

  return (
    <div className="space-y-6 max-w-4xl">
      {step === 'scan' && (
        <ScanStep
          discovery={discovery}
          scanning={scanning}
          uploading={uploading}
          previewing={previewing}
          previewingSource={selectedSource}
          includeEpisodic={includeEpisodic}
          onIncludeEpisodicChange={setIncludeEpisodic}
          agents={agents}
          targetAgentId={targetAgentId}
          onTargetAgentIdChange={setTargetAgentId}
          onScan={() => handleScan(true)}
          onUpload={handleUpload}
          onPreview={handlePreview}
          pasteText={pasteText}
          pasting={pasting}
          pasteModelExtraction={pasteModelExtraction}
          onPasteTextChange={setPasteText}
          onPasteModelExtractionChange={setPasteModelExtraction}
          onPastePreview={() => void handlePastePreview()}
          t={t}
        />
      )}
      {step === 'preview' && dryRunResult && selectedSource && (
        <PreviewStep
          source={selectedSource}
          dryRun={dryRunResult}
          importing={importing}
          importSecrets={importSecrets}
          onImportSecretsChange={setImportSecrets}
          importSessions={importSessions}
          onImportSessionsChange={setImportSessions}
          onConfirm={handleConfirmImport}
          onBack={handleBackToScan}
          t={t}
        />
      )}
      {step === 'result' && importResult && (
        <ResultStep
          result={importResult}
          skillSubmitResult={skillSubmitResult}
          skillSubmitFailed={skillSubmitFailed}
          secretsImport={secretsImport}
          rollingBack={rollingBack}
          onRollback={handleRollback}
          onRetrySkillSubmit={handleRetrySkillSubmit}
          retryingSkills={retryingSkills}
          onDone={handleBackToScan}
          workspaceBindCandidates={workspaceBindCandidates}
          migrationSource={selectedSource?.competitor ?? null}
          t={t}
        />
      )}
    </div>
  );
});

MigrationWizardSection.displayName = 'MigrationWizardSection';
export default MigrationWizardSection;
