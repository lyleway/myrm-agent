'use client';

import { memo, useState, useEffect, type ComponentProps } from 'react';
import { useTranslations } from 'use-intl';
import { useSearchParams } from 'next/navigation';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/primitives/tabs';
import { Settings, Info } from 'lucide-react';
import { defaultSubTabResolver, useSettingsSubTabUrl } from '@/hooks/settings/useSettingsSubTabUrl';
import SystemSection from './SystemSection';
import AboutSection from './AboutSection';
import TrustBadgeCard from './TrustBadgeCard';
import RecoveryGuideCard from './RecoveryGuideCard';
import StackUpdatePanel from './stack-update';

const SystemCenterSection = memo(() => {
  const t = useTranslations('settings');
  const tDescription = useTranslations('settings.systemCenter.tabDescriptions');
  const searchParams = useSearchParams();
  const { handleTabChange: syncTabChange } = useSettingsSubTabUrl('system');

  const sub = searchParams.get('sub');
  const [prevSub, setPrevSub] = useState(sub);
  const [activeTab, setActiveTab] = useState<string>(() => (sub === 'about' ? 'about' : 'settings'));

  if (sub !== prevSub) {
    setPrevSub(sub);
    setActiveTab(sub === 'about' ? 'about' : 'settings');
  }

  const handleTabChange = (value: string) => {
    syncTabChange(value, setActiveTab, defaultSubTabResolver('settings'));
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-2xl font-bold tracking-tight text-foreground">{t('menu.system')}</h1>
        <p className="text-sm text-muted-foreground">{tDescription(activeTab === 'about' ? 'about' : 'settings')}</p>
      </div>

      <Tabs value={activeTab} onValueChange={handleTabChange} className="w-full">
        <TabsList className="grid w-full max-w-md grid-cols-2 bg-secondary/50 backdrop-blur-sm p-1 rounded-xl border border-border/40 mb-6">
          <TabsTrigger
            value="settings"
            className="flex items-center justify-center gap-1.5 sm:gap-2 py-2 min-w-0 text-sm font-medium rounded-lg transition-all"
          >
            <Settings className="h-4 w-4 shrink-0" />
            <span className="truncate">{t('menu.system')}</span>
          </TabsTrigger>
          <TabsTrigger
            value="about"
            className="flex items-center justify-center gap-1.5 sm:gap-2 py-2 min-w-0 text-sm font-medium rounded-lg transition-all"
          >
            <IconInfo className="h-4 w-4 shrink-0" />
            <span className="truncate">{t('menu.about')}</span>
          </TabsTrigger>
        </TabsList>

        <TabsContent value="settings" tabIndex={-1}>
          <SystemSection />
        </TabsContent>
        <TabsContent value="about" tabIndex={-1}>
          <div className="space-y-6">
            <TrustBadgeCard />
            <RecoveryGuideCard />
            <StackUpdatePanel />
            <AboutSection />
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
});

// Helper wrapper for the Info icon since Lucide's Info is sometimes styled as IconInfo in pre-existing packages, but let's use Lucide Info icon
const IconInfo = (props: ComponentProps<typeof Info>) => <Info {...props} />;

SystemCenterSection.displayName = 'SystemCenterSection';

export default SystemCenterSection;
