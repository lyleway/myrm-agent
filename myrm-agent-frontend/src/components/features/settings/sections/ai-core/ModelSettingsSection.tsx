'use client';

import { memo, useState, useEffect } from 'react';
import { useTranslations } from 'use-intl';
import { useSearchParams } from 'next/navigation';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/primitives/tabs';
import { IconCpu, IconSliders } from '@/components/features/icons/PremiumIcons';
import { useSettingsSubTabUrl } from '@/hooks/settings/useSettingsSubTabUrl';
import ModelServiceSection from './ModelServiceSection';
import DefaultModelSection from './DefaultModelSection';
import ModelOrchestrationPlaybookCard from './ModelOrchestrationPlaybookCard';

const ModelSettingsSection = memo(() => {
  const t = useTranslations('settings');
  const tDescription = useTranslations('settings.modelCenter.tabDescriptions');
  const searchParams = useSearchParams();
  const { handleTabChange: syncTabChange } = useSettingsSubTabUrl('models');

  // URL query parameter 'sub' determines the active sub-tab
  const [activeTab, setActiveTab] = useState<string>('providers');

  useEffect(() => {
    const sub = searchParams.get('sub');
    if (sub === 'default' || sub === 'defaultModel') {
      setActiveTab('default');
    } else {
      setActiveTab('providers');
    }
  }, [searchParams]);

  const handleTabChange = (value: string) => {
    syncTabChange(value, setActiveTab, (tabValue) => (tabValue === 'default' ? 'default' : null));
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-2xl font-bold tracking-tight text-foreground">{t('menu.models')}</h1>
        <p className="text-sm text-muted-foreground">
          {tDescription(activeTab === 'default' ? 'default' : 'providers')}
        </p>
      </div>

      <ModelOrchestrationPlaybookCard />

      <Tabs value={activeTab} onValueChange={handleTabChange} className="w-full">
        <TabsList className="grid w-full max-w-md grid-cols-2 h-auto min-h-10 bg-secondary/50 backdrop-blur-sm p-1 rounded-xl border border-border/40 mb-6">
          <TabsTrigger
            value="providers"
            className="flex items-center justify-center gap-2 py-2 min-w-0 text-sm font-medium rounded-lg transition-all"
          >
            <IconSliders className="h-4 w-4 shrink-0" />
            <span className="truncate">{t('menu.models')}</span>
          </TabsTrigger>
          <TabsTrigger
            value="default"
            className="flex items-center justify-center gap-2 py-2 min-w-0 text-sm font-medium rounded-lg transition-all"
          >
            <IconCpu className="h-4 w-4 shrink-0" />
            <span className="truncate">{t('menu.defaultModel')}</span>
          </TabsTrigger>
        </TabsList>

        <TabsContent value="providers" tabIndex={-1}>
          <ModelServiceSection />
        </TabsContent>
        <TabsContent value="default" tabIndex={-1}>
          <DefaultModelSection />
        </TabsContent>
      </Tabs>
    </div>
  );
});

ModelSettingsSection.displayName = 'ModelSettingsSection';

export default ModelSettingsSection;
