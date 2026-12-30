import { useMemo, useRef } from 'react';
import { Folder } from 'lucide-react';
import { useVirtualizer } from '@tanstack/react-virtual';
import type { TreeNode } from '@/services/wikiService';
import { flattenFolderTree } from './wikiTreeModel';

const ROW_HEIGHT = 32;
const INDENT = 16;

interface WikiFolderSelectTreeProps {
  data: TreeNode[];
  height: number;
  selectedFolder: string | null;
  onSelectFolder: (folderId: string) => void;
}

export function WikiFolderSelectTree({ data, height, selectedFolder, onSelectFolder }: WikiFolderSelectTreeProps) {
  const parentRef = useRef<HTMLDivElement>(null);
  const rows = useMemo(() => flattenFolderTree(data), [data]);
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => ROW_HEIGHT,
    initialRect: { width: 320, height: height },
    overscan: 10,
  });

  const virtualItems = virtualizer.getVirtualItems();
  const renderedItems =
    virtualItems.length > 0
      ? virtualItems
      : rows.map((_, index) => ({ index, start: index * ROW_HEIGHT }));

  return (
    <div ref={parentRef} style={{ height, overflow: 'auto' }} role="tree">
      <div style={{ height: `${Math.max(virtualizer.getTotalSize(), rows.length * ROW_HEIGHT)}px`, position: 'relative' }}>
        {renderedItems.map((virtualItem) => {
          const row = rows[virtualItem.index];
          if (!row) {
            return null;
          }
          const isSelected = selectedFolder === row.node.id;
          return (
            <div
              key={row.node.id}
              role="treeitem"
              aria-selected={isSelected}
              style={{
                position: 'absolute',
                top: 0,
                left: 0,
                width: '100%',
                height: `${ROW_HEIGHT}px`,
                transform: `translateY(${virtualItem.start}px)`,
                paddingLeft: `${row.depth * INDENT + 8}px`,
              }}
            >
              <button
                type="button"
                className={`flex h-8 w-full items-center gap-2 px-2 text-left cursor-pointer rounded-md hover:bg-muted/50 transition-colors ${
                  isSelected ? 'bg-primary/20 text-primary font-medium' : ''
                }`}
                onClick={() => onSelectFolder(row.node.id)}
              >
                <Folder className="w-4 h-4 shrink-0 text-primary" />
                <span className="truncate text-sm">{row.node.name}</span>
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
