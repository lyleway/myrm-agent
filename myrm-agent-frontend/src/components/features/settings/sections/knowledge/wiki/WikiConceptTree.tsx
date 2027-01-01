
import { useTranslations } from 'use-intl';
import { ChevronRight, ChevronDown, Folder, FileText, Edit2 } from 'lucide-react';
import { IconLoader, IconTrash } from '@/components/features/icons/PremiumIcons';
import { cn } from '@/lib/utils/classnameUtils';
import type { TreeNode } from '@/services/wikiService';
import type { Concept } from '@/services/wikiService';
import type { DeleteTarget } from './useWikiConceptsList';
import { REVEAL_ON_HOVER } from '@/lib/utils/a11y';
import { VirtualWikiTree } from './VirtualWikiTree';
import type { WikiTreeApi } from './wikiTreeModel';

interface WikiConceptTreeProps {
  treeRef: React.RefObject<WikiTreeApi | null>;
  treeData: TreeNode[];
  query: string;
  treeHeight: number;
  isLoading: boolean;
  selectedConcept: Concept | null;
  isDeleting: string | null;
  onMove: (args: { dragIds: string[]; parentId: string | null; index: number }) => void;
  onSelectConcept: (id: string) => void;
  onRename: (id: string, currentName: string, e?: React.MouseEvent) => void;
  onDelete: (target: DeleteTarget) => void;
}

export function WikiConceptTree({
  treeRef,
  treeData,
  query,
  treeHeight,
  isLoading,
  selectedConcept,
  isDeleting,
  onMove,
  onSelectConcept,
  onRename,
  onDelete,
}: WikiConceptTreeProps) {
  const t = useTranslations('settings.wiki.concepts');

  if (isLoading) {
    return (
      <div className="flex justify-center p-8">
        <IconLoader className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (treeData.length === 0) {
    return <div className="text-center p-8 text-muted-foreground">{t('noResults')}</div>;
  }

  return (
    <VirtualWikiTree
      treeRef={treeRef}
      treeData={treeData}
      query={query}
      height={treeHeight}
      activateDirectories
      onMove={onMove}
      onActivate={(node) => {
        if (!node.is_dir) {
          void onSelectConcept(node.id);
        }
      }}
      renderRow={({ node, isOpen, isFocused, dragHandleProps }) => {
        const isSelected = selectedConcept?.name === node.id;

        return (
          <div
            {...dragHandleProps}
            className={cn(
              'group flex h-8 items-center justify-between px-2 cursor-pointer hover:bg-muted/50 transition-colors',
              isSelected && 'bg-muted border-l-2 border-l-primary',
              isFocused && !isSelected && 'ring-1 ring-inset ring-ring',
            )}
          >
            <div className="flex items-center gap-2 overflow-hidden pointer-events-none">
              {node.is_dir ? (
                isOpen ? (
                  <ChevronDown className="w-4 h-4 shrink-0 text-muted-foreground" />
                ) : (
                  <ChevronRight className="w-4 h-4 shrink-0 text-muted-foreground" />
                )
              ) : (
                <span className="w-4 shrink-0" />
              )}

              {node.is_dir ? (
                <Folder className="w-4 h-4 shrink-0 text-primary" />
              ) : (
                <FileText className="w-4 h-4 shrink-0 text-muted-foreground" />
              )}

              {node.ingest_status === 'tracked-modified' && (
                <span
                  className="h-2 w-2 shrink-0 rounded-full bg-amber-500 dark:bg-amber-400"
                  title={t('staleSourceModified')}
                  aria-label={t('staleSourceModified')}
                />
              )}

              <span className="font-medium truncate text-sm">{node.name}</span>
            </div>

            <div
              data-wiki-node-action
              className={cn('flex items-center gap-1 transition-opacity', REVEAL_ON_HOVER)}
              onClick={(e) => {
                e.preventDefault();
                e.stopPropagation();
              }}
              role="presentation"
            >
              <button
                type="button"
                aria-label={t('rename')}
                className="h-8 w-8 min-h-[32px] min-w-[32px] flex items-center justify-center rounded-full text-muted-foreground hover:text-primary hover:bg-primary/10"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  onRename(node.id, node.name, e);
                }}
              >
                <Edit2 className="h-3 w-3 pointer-events-none" />
              </button>
              <button
                type="button"
                aria-label={t('delete')}
                className="h-8 w-8 min-h-[32px] min-w-[32px] flex items-center justify-center rounded-full text-destructive-text hover:bg-destructive/10"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  onDelete({ name: node.id, isDir: node.is_dir });
                }}
              >
                {isDeleting === node.id ? (
                  <IconLoader className="h-3 w-3 animate-spin pointer-events-none" />
                ) : (
                  <IconTrash className="h-3 w-3 pointer-events-none" />
                )}
              </button>
            </div>
          </div>
        );
      }}
    />
  );
}
