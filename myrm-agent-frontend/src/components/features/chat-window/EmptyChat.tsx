import React from 'react';
import { useTranslations } from 'next-intl';
import { useFeatureGateStore } from '@/store/useFeatureGateStore';
import { useChatTurnPrewarm } from '@/hooks/chat/useChatTurnPrewarm';
import CompanionWidget from '../companion/CompanionWidget';
import AgentConfigPanel from './agent-config-panel/AgentConfigPanel';
import { AgentIdentityChip } from './AgentIdentityChip';
import IncognitoNotice from './IncognitoNotice';
import MessageInput from './MessageInput';
import MigrationDiscoveryBanner from './MigrationDiscoveryBanner';
import NoProviderBanner from './NoProviderBanner';
import ResourcePressureBanner from './ResourcePressureBanner';
import SamplePrompts from './SamplePrompts';
import UpdateNudgeBanner from './UpdateNudgeBanner';

const EmptyChat = React.memo(() => {
  const t = useTranslations('chat');
  const isCompanionEnabled = useFeatureGateStore((s) => s.isEnabled('companion_mode'));
  useChatTurnPrewarm({ autoOnMount: true });

  const title = t('researchBegins');

  return (
    <div className="relative overflow-visible">
      <div className="flex flex-col items-center max-w-[740px] mx-auto px-4 pt-[8vh] sm:pt-[20vh] pb-4 space-y-5">
        <div className="flex flex-col items-center gap-3">
          <AgentIdentityChip variant="hero" />
          <h2
            data-testid="empty-chat-title"
            className="text-foreground text-2xl sm:text-[28px] font-medium tracking-[-0.025em] text-center"
          >
            {title}
          </h2>
        </div>
        <NoProviderBanner />
        <div className="flex items-end gap-2 w-full">
          {isCompanionEnabled && <CompanionWidget />}
          <div className="flex-1 min-w-0">
            <MessageInput loading={false} focusOnMount />
          </div>
        </div>

        <IncognitoNotice />

        {/* Urgent first: the optional offers arrive later and slot in below it instead of pushing it down. */}
        <ResourcePressureBanner />

        <MigrationDiscoveryBanner />

        <UpdateNudgeBanner />

        <SamplePrompts />
      </div>

      <div className="max-w-[740px] mx-auto px-4">
        <AgentConfigPanel className="mt-4 mb-8" />
      </div>
    </div>
  );
});

EmptyChat.displayName = 'EmptyChat';

export default EmptyChat;
