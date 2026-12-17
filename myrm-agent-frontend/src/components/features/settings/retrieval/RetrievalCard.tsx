'use client';

import { memo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { useShallow } from 'zustand/react/shallow';
import { IconDatabase } from '@/components/features/icons/PremiumIcons';
import MemoryMigrationNotice from '@/components/features/memory/settings/MemoryMigrationNotice';
import { Skeleton } from '@/components/primitives/skeleton';
import { EMBEDDING_PROVIDERS, getPresetModel } from '@/lib/search/retrievalProviders';
import useRetrievalStore from '@/store/useRetrievalStore';
import { ModelCardTitle } from '../default-model/ModelCardParts';
import SettingsSection from '../sections/SettingsSection';
import AdvancedSetup from './AdvancedSetup';
import DisclosureNotice from './DisclosureNotice';
import EmbeddingRow from './EmbeddingRow';
import QuickSetup from './QuickSetup';
import { enableEmbedding, readQuickCredentials, type QuickCredentials } from './retrievalSetup';

/**
 * Semantic search (embedding) behind one provider and key.
 * The quick setup shows until the embedding model is applied; once it is, changes go through the advanced section.
 */
const RetrievalCard = memo(() => {
  const t = useTranslations('settings.retrieval');
  const retrieval = useRetrievalStore(
    useShallow((state) => ({
      isInitialized: state.isInitialized,
      embeddingConfig: state.embeddingConfig,
      embeddingApplied: state.embeddingApplied,
      embeddingApplyStatus: state.embeddingApplyStatus,
      embeddingApplyMessage: state.embeddingApplyMessage,
    })),
  );
  // Fields the user has changed; the others keep following the store, so a late sync still shows through.
  const [edits, setEdits] = useState<Partial<QuickCredentials>>({});
  const credentials: QuickCredentials = { ...readQuickCredentials(retrieval.embeddingConfig), ...edits };

  return (
    <SettingsSection
      title={
        <ModelCardTitle
          icon={<IconDatabase className="w-5 h-5 text-blue-500" />}
          tint="bg-blue-500/10"
          title={t('card.title')}
        />
      }
      description={t('card.description')}
    >
      {retrieval.isInitialized ? (
        <>
          {!retrieval.embeddingApplied && (
            <QuickSetup
              credentials={credentials}
              onChange={(edit) => setEdits((current) => ({ ...current, ...edit }))}
            />
          )}
          <EmbeddingRow
            applied={retrieval.embeddingApplied}
            status={retrieval.embeddingApplyStatus}
            message={retrieval.embeddingApplyMessage}
            presetModel={getPresetModel(EMBEDDING_PROVIDERS, credentials.providerId)}
            onEnable={() => void enableEmbedding(credentials)}
          />
          <MemoryMigrationNotice />
          <DisclosureNotice />
          <AdvancedSetup />
        </>
      ) : (
        <div className="space-y-4">
          <Skeleton className="h-24 w-full rounded-xl" />
          <Skeleton className="h-24 w-full rounded-xl" />
        </div>
      )}
    </SettingsSection>
  );
});

RetrievalCard.displayName = 'RetrievalCard';

export default RetrievalCard;
