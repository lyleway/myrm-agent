'use client';

import { memo, useState, useEffect } from 'react';
import { useTranslations } from 'use-intl';
import { useSearchParams } from 'next/navigation';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/primitives/tabs';
import { Clock3, Layers3, ShieldAlert, Workflow } from 'lucide-react';
import { IconGlow } from '@/components/features/icons/PremiumIcons';
import { defaultSubTabResolver, useSettingsSubTabUrl } from '@/hooks/settings/useSettingsSubTabUrl';
import SkillsSection from './SkillsSection';
import { PendingEvolutionsDashboard } from '@/components/features/skills/PendingEvolutionsDashboard';
import { EvolutionRejectionDashboard } from '@/components/features/skills/EvolutionRejectionDashboard';
import CompoundingChecklistSection from './CompoundingChecklistSection';
import WorkflowTemplateLibrarySection from './WorkflowTemplateLibrarySection';

const UnifiedSkillsSection = memo(() => {
  const t = useTranslations('settings');
  const searchParams = useSearchParams();
  const { handleTabChange: syncTabChange } = useSettingsSubTabUrl('skills');

  const [activeTab, setActiveTab] = useState<string>('inventory');

  useEffect(() => {
    const sub = searchParams.get('sub');
    if (sub === 'pending' || sub === 'evolutionPending') {
      setActiveTab('pending');
    } else if (sub === 'rejections' || sub === 'evolutionRejection') {
      setActiveTab('rejections');
    } else if (sub === 'compounding') {
      setActiveTab('compounding');
    } else if (sub === 'workflowTemplates') {
      setActiveTab('workflowTemplates');
    } else {
      setActiveTab('inventory');
    }
  }, [searchParams]);

  const handleTabChange = (value: string) => {
    syncTabChange(value, setActiveTab, defaultSubTabResolver('inventory'));
  };

  const subtitle =
    activeTab === 'workflowTemplates'
      ? t('skills.workflowTemplates.subtitle')
      : activeTab === 'compounding'
        ? t('skills.compounding.subtitle')
        : activeTab === 'inventory'
          ? t('skills.tabSubtitles.inventory')
          : activeTab === 'pending'
            ? t('skills.tabSubtitles.pending')
            : t('skills.tabSubtitles.rejections');

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-2xl font-bold tracking-tight text-foreground">{t('menu.skills')}</h1>
        <p className="text-sm text-muted-foreground">{subtitle}</p>
      </div>

      <Tabs value={activeTab} onValueChange={handleTabChange} className="w-full">
        <TabsList className="grid w-full max-w-3xl grid-cols-2 sm:grid-cols-5 bg-secondary/50 backdrop-blur-sm p-1 rounded-xl border border-border/40 mb-6">
          <TabsTrigger
            value="inventory"
            className="flex items-center justify-center gap-1.5 sm:gap-2 py-2 min-w-0 text-sm font-medium rounded-lg transition-all"
          >
            <IconGlow className="h-4 w-4 shrink-0" />
            <span className="truncate">{t('menu.skills')}</span>
          </TabsTrigger>
          <TabsTrigger
            value="compounding"
            className="flex items-center justify-center gap-1.5 sm:gap-2 py-2 min-w-0 text-sm font-medium rounded-lg transition-all"
          >
            <Workflow className="h-4 w-4 shrink-0" />
            <span className="truncate">{t('skills.compounding.tab')}</span>
          </TabsTrigger>
          <TabsTrigger
            value="workflowTemplates"
            className="flex items-center justify-center gap-1.5 sm:gap-2 py-2 min-w-0 text-sm font-medium rounded-lg transition-all"
          >
            <Layers3 className="h-4 w-4 shrink-0" />
            <span className="truncate">{t('skills.workflowTemplates.tab')}</span>
          </TabsTrigger>
          <TabsTrigger
            value="pending"
            className="flex items-center justify-center gap-1.5 sm:gap-2 py-2 min-w-0 text-sm font-medium rounded-lg transition-all"
          >
            <Clock3 className="h-4 w-4 shrink-0" />
            <span className="truncate">{t('menu.evolutionPending')}</span>
          </TabsTrigger>
          <TabsTrigger
            value="rejections"
            className="flex items-center justify-center gap-1.5 sm:gap-2 py-2 min-w-0 text-sm font-medium rounded-lg transition-all"
          >
            <ShieldAlert className="h-4 w-4 shrink-0" />
            <span className="truncate">{t('menu.evolutionRejection')}</span>
          </TabsTrigger>
        </TabsList>

        <TabsContent value="inventory">
          <SkillsSection initialSearch={searchParams.get('search') ?? undefined} />
        </TabsContent>
        <TabsContent value="compounding">
          <CompoundingChecklistSection />
        </TabsContent>
        <TabsContent value="workflowTemplates">
          <WorkflowTemplateLibrarySection />
        </TabsContent>
        <TabsContent value="pending">
          <PendingEvolutionsDashboard />
        </TabsContent>
        <TabsContent value="rejections">
          <EvolutionRejectionDashboard />
        </TabsContent>
      </Tabs>
    </div>
  );
});

UnifiedSkillsSection.displayName = 'UnifiedSkillsSection';

export default UnifiedSkillsSection;
