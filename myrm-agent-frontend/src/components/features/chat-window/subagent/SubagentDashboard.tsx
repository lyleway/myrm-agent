/**
 * [INPUT]
 * - ./useSubagentDashboard (POS: 子智能体面板状态、树数据、委托暂停、全部停止与深链状态)
 * - ./SubagentDashboardControls::{SortFilterBar, HeaderSummary, ViewTab} (POS: 面板纯展示控件)
 * - components/features/chat-window/subagent/AgentWorkMap::AgentWorkMap (POS: 子智能体拓扑画布组件，仅 canvas tab 动态加载)
 * - components/features/chat-window/subagent/SubagentTree::SubagentTreeNode (POS: 子智能体树节点渲染组件)
 * - components/features/chat-window/subagent/SubagentGantt::MiniGantt (POS: 迷你甘特图并行时间线组件)
 *
 * [OUTPUT]
 * SubagentDashboard: 子智能体全景监控与协同控制中心（支持树/画布视图、任务阶段感知与深链定位）
 *
 * [POS]
 * 子智能体协作控制面板。提供全量多智能体执行拓扑、耗时/Token 预算监控、阶段任务计数与单节点定位高亮能力。
 */

import dynamic from '@/lib/dynamic';
import { useTranslations } from 'use-intl';
import {
  Gauge,
  ListTree,
  Loader2,
  Network,
  PauseCircle,
  PlayCircle,
  StopCircle,
} from 'lucide-react';
import { ConfirmDialog } from '@/components/features/app-shell/confirm-dialog';
import { Button } from '@/components/primitives/button';
import { ScrollArea } from '@/components/primitives/scroll-area';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/primitives/sheet';
import { deriveStageTaskCounts } from '@/lib/utils/subagent/stageTaskCount';
import { AgentToolDiagnostics } from '../AgentToolDiagnostics';
import { MiniGantt } from './SubagentGantt';
import { SubagentTreeNode } from './SubagentTree';
import { StageTaskCountStrip } from './StageTaskCountStrip';
import { SubagentDetailDrawer } from './SubagentDetailDrawer';
import { SubagentInsightsView } from './SubagentInsightsView';
import { SubagentRoleChainPresetChips } from './SubagentRoleChainPresetChips';
import { HeaderSummary, SortFilterBar, ViewTab } from './SubagentDashboardControls';
import { useSubagentDashboard } from './useSubagentDashboard';

const AgentWorkMap = dynamic(() => import('./AgentWorkMap'), {
  ssr: false,
  loading: () => (
    <div className="flex h-full w-full items-center justify-center">
      <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" aria-hidden="true" />
    </div>
  ),
});

export const SubagentDashboard = ({ chatId: chatIdProp }: { chatId?: string }) => {
  const t = useTranslations('subagentDashboard');
  const {
    open,
    setOpen,
    stopAllOpen,
    setStopAllOpen,
    delegationPaused,
    sortMode,
    setSortMode,
    filterMode,
    setFilterMode,
    viewMode,
    setViewMode,
    detailNode,
    detailOpen,
    setDetailOpen,
    handleOpenDetail,
    handleCanvasNodeClick,
    nodes,
    fissionBatch,
    chatId,
    treeNodes,
    displayNodes,
    displayFlatNodes,
    runningCount,
    handleToggleDelegationPause,
    handleStopAll,
  } = useSubagentDashboard(chatIdProp);

  if (treeNodes.length === 0 && !(fissionBatch && fissionBatch.total > 0)) {
    return null;
  }

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <Button
          data-testid="subagent-dashboard-trigger"
          variant={runningCount > 0 ? 'default' : 'outline'}
          size="sm"
          className="fixed top-16 right-4 z-50 shadow-md gap-2 max-sm:left-4 max-sm:right-4 max-sm:w-[calc(100vw-2rem)]"
        >
          {runningCount > 0 ? <Loader2 className="w-4 h-4 animate-spin" /> : <Network className="w-4 h-4" />}
          <span>{runningCount > 0 ? t('activeCount', { count: runningCount }) : t('dashboardButton')}</span>
        </Button>
      </SheetTrigger>
      <SheetContent
        data-testid="subagent-dashboard-panel"
        className="flex w-full max-w-[100vw] flex-col p-0 sm:w-[540px] sm:max-w-[540px]"
      >
        <SheetHeader className="p-6 pb-2 border-b">
          <div className="flex items-start justify-between gap-3">
            <div>
              <SheetTitle className="flex items-center gap-2">
                <Network className="w-5 h-5 text-primary" />
                {t('title')}
                <div className="ml-2 border-l pl-2 border-border/50 h-5 flex items-center">
                  <AgentToolDiagnostics agentId="base_agent" />
                </div>
              </SheetTitle>
              <SheetDescription>{t('description')}</SheetDescription>
              <HeaderSummary nodes={treeNodes} />
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Button
                variant={delegationPaused ? 'secondary' : 'outline'}
                size="sm"
                className="gap-2"
                onClick={() => void handleToggleDelegationPause()}
                data-testid="delegation-pause-toggle"
              >
                {delegationPaused ? <PlayCircle className="w-4 h-4" /> : <PauseCircle className="w-4 h-4" />}
                {delegationPaused ? t('delegationResumeButton') : t('delegationPauseButton')}
              </Button>
              {runningCount > 0 && (
                <Button
                  variant="destructive"
                  size="sm"
                  className="gap-2"
                  onClick={() => setStopAllOpen(true)}
                  data-testid="subagent-stop-all-btn"
                >
                  <StopCircle className="w-4 h-4" />
                  {t('stopAll')}
                </Button>
              )}
            </div>
          </div>
        </SheetHeader>
        <div className="px-4 py-2 border-b border-border/30 bg-muted/20">
          <SubagentRoleChainPresetChips compact />
        </div>
        <div className="flex items-center gap-1.5 px-4 pt-3 pb-2 border-b border-border/30">
          <ViewTab
            active={viewMode === 'tree'}
            onClick={() => setViewMode('tree')}
            icon={ListTree}
            label={t('treeTab')}
            testId="subagent-view-tab-tree"
          />
          <ViewTab
            active={viewMode === 'canvas'}
            onClick={() => setViewMode('canvas')}
            icon={Network}
            label={t('canvasTab')}
            testId="subagent-view-tab-canvas"
          />
          <ViewTab
            active={viewMode === 'insights'}
            onClick={() => setViewMode('insights')}
            icon={Gauge}
            label={t('insightsTab') || 'Insights'}
            testId="subagent-view-tab-insights"
          />
        </div>
        {/* Stage Task Count Progress Strip */}
        <div className="px-4 py-2 border-b border-border/30 bg-muted/10">
          <StageTaskCountStrip summary={deriveStageTaskCounts(nodes)} />
        </div>
        {viewMode === 'canvas' ? (
          <div className="flex-1 min-h-0">
            <AgentWorkMap chatId={chatId || undefined} onNodeClick={handleCanvasNodeClick} />
          </div>
        ) : viewMode === 'insights' ? (
          <ScrollArea className="flex-1 p-4">
            <SubagentInsightsView
              nodes={nodes}
              onSelectNode={(taskId) => {
                const target = nodes[taskId];
                if (target) {
                  handleOpenDetail(target);
                }
              }}
            />
          </ScrollArea>
        ) : (
          <ScrollArea className="flex-1 p-4">
            <div className="flex flex-col pb-10">
              {Object.keys(nodes).length > 1 && (
                <div className="mb-3 pb-2 border-b border-border/30">
                  <SortFilterBar
                    sort={sortMode}
                    onSortChange={setSortMode}
                    filter={filterMode}
                    onFilterChange={setFilterMode}
                  />
                </div>
              )}
              <MiniGantt nodes={displayFlatNodes} />
              {fissionBatch && fissionBatch.total > 0 && (
                <div
                  data-testid="subagent-fission-summary"
                  className={`mb-4 rounded-lg border p-3 text-sm ${
                    fissionBatch.failed > 0 ? 'border-amber-500/30 bg-amber-500/5' : 'border-primary/20 bg-primary/5'
                  }`}
                >
                  <div className="font-medium text-foreground">{t('swarmFissionGroup')}</div>
                  <div className="mt-1 text-muted-foreground">
                    {fissionBatch.partial
                      ? t('swarmFissionPartialProgress', {
                          completed: String(fissionBatch.completed),
                          failed: String(fissionBatch.failed),
                          total: String(fissionBatch.total),
                        })
                      : t('swarmFissionProgress', {
                          completed: String(fissionBatch.completed),
                          total: String(fissionBatch.total),
                        })}
                    {fissionBatch.active ? (
                      <Loader2 className="ml-2 inline h-3.5 w-3.5 animate-spin text-primary" />
                    ) : null}
                  </div>
                </div>
              )}
              {displayNodes.map((node) => (
                <SubagentTreeNode
                  key={node.task_id}
                  node={node}
                  chatId={chatId || ''}
                  setOpen={setOpen}
                  onOpenDetail={handleOpenDetail}
                />
              ))}
            </div>
          </ScrollArea>
        )}
      </SheetContent>
      <SubagentDetailDrawer
        node={detailNode}
        open={detailOpen}
        onOpenChange={setDetailOpen}
        chatId={chatId || undefined}
      />
      <ConfirmDialog
        open={stopAllOpen}
        onOpenChange={setStopAllOpen}
        title={t('stopAllConfirmTitle')}
        description={t('stopAllConfirmDescription')}
        confirmText={t('stopAllConfirmAction')}
        cancelText={t('cancelConfirmCancel')}
        loadingText={t('stopAllConfirmLoading')}
        variant="destructive"
        onConfirm={handleStopAll}
      />
    </Sheet>
  );
};

export default SubagentDashboard;
