/**
 * [INPUT]
 * - @tanstack/react-virtual::useVirtualizer (POS: 扁平虚拟列表)
 * - ./wikiTreeModel (POS: 树节点扁平化与 WikiTreeApi 类型)
 *
 * [OUTPUT]
 * - VirtualWikiTree: 受控展开/键盘导航/原生拖放的可访问虚拟 Wiki 树。
 *
 * [POS]
 * 取代 react-arborist 的 Tree：只渲染视口内行，保留角色 tree/treeitem、方向键与空格激活、文件夹展开收起、
 * 拖到文件夹上移动节点，以及供上层聚焦/展开定位的 WikiTreeApi。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type React from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import type { TreeNode } from '@/services/wikiService';
import { flattenWikiTree, type FlatTreeRow, type WikiTreeApi } from './wikiTreeModel';

const ROW_HEIGHT = 32;
const INDENT = 16;

export interface VirtualWikiTreeProps {
  treeRef?: React.RefObject<WikiTreeApi | null>;
  treeData: TreeNode[];
  query?: string;
  height: number;
  onActivate: (node: TreeNode) => void;
  onMove?: (args: { dragIds: string[]; parentId: string | null; index: number }) => void;
  disableDropOnFile?: boolean;
  activateDirectories?: boolean;
  renderRow: (args: {
    node: TreeNode;
    depth: number;
    isOpen: boolean;
    isFocused: boolean;
    style: React.CSSProperties;
    dragHandleProps: React.HTMLAttributes<HTMLDivElement>;
    toggle: () => void;
  }) => React.ReactNode;
}

export function VirtualWikiTree({
  treeRef,
  treeData,
  query = '',
  height,
  onActivate,
  onMove,
  disableDropOnFile = true,
  activateDirectories = false,
  renderRow,
}: VirtualWikiTreeProps) {
  const parentRef = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const [focusedIndex, setFocusedIndex] = useState(0);
  const [draggedId, setDraggedId] = useState<string | null>(null);
  const [dropTargetId, setDropTargetId] = useState<string | null>(null);

  const rows = useMemo(() => flattenWikiTree(treeData, expanded, query), [treeData, expanded, query]);

  const focusedRow = rows[focusedIndex];
  const focusedNode = useMemo<WikiTreeApi['focusedNode']>(
    () => (focusedRow ? { id: focusedRow.node.id, data: focusedRow.node } : null),
    [focusedRow],
  );

  useEffect(() => {
    const api: WikiTreeApi = {
      focusedNode,
      open: (id: string) => {
        setExpanded((prev) => {
          if (prev.has(id)) {
            return prev;
          }
          const next = new Set(prev);
          next.add(id);
          return next;
        });
      },
    };
    if (treeRef) {
      treeRef.current = api;
    }
    return () => {
      if (treeRef && treeRef.current === api) {
        treeRef.current = null;
      }
    };
  }, [treeRef, focusedNode]);

  useEffect(() => {
    if (focusedIndex >= rows.length) {
      setFocusedIndex(Math.max(rows.length - 1, 0));
    }
  }, [rows.length, focusedIndex]);

  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => ROW_HEIGHT,
    initialRect: { width: 320, height: height },
    overscan: 12,
  });

  const toggleRow = useCallback((id: string) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }, []);

  const focusIndex = useCallback(
    (index: number) => {
      if (rows.length === 0) {
        return;
      }
      const clamped = Math.max(0, Math.min(index, rows.length - 1));
      setFocusedIndex(clamped);
      virtualizer.scrollToIndex(clamped);
    },
    [rows.length, virtualizer],
  );

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLDivElement>) => {
      const current = rows[focusedIndex];
      if (!current) {
        return;
      }
      const isDir = current.node.is_dir;
      const isOpen = expanded.has(current.node.id);
      switch (event.key) {
        case 'ArrowDown':
          event.preventDefault();
          focusIndex(focusedIndex + 1);
          break;
        case 'ArrowUp':
          event.preventDefault();
          focusIndex(focusedIndex - 1);
          break;
        case 'ArrowRight':
          event.preventDefault();
          if (isDir && current.hasChildren) {
            if (!isOpen) {
              toggleRow(current.node.id);
            } else {
              focusIndex(focusedIndex + 1);
            }
          }
          break;
        case 'ArrowLeft':
          event.preventDefault();
          if (isDir && isOpen) {
            toggleRow(current.node.id);
          } else if (current.parentId) {
            const parentIndex = rows.findIndex((row) => row.node.id === current.parentId);
            if (parentIndex >= 0) {
              focusIndex(parentIndex);
            }
          }
          break;
        case 'Home':
          event.preventDefault();
          focusIndex(0);
          break;
        case 'End':
          event.preventDefault();
          focusIndex(rows.length - 1);
          break;
        case ' ':
        case 'Enter':
          event.preventDefault();
          if (isDir && current.hasChildren && activateDirectories) {
            toggleRow(current.node.id);
          } else {
            onActivate(current.node);
          }
          break;
        default:
          break;
      }
    },
    [activateDirectories, expanded, focusIndex, focusedIndex, onActivate, rows, toggleRow],
  );

  const handleDrop = useCallback(
    (row: FlatTreeRow) => {
      if (!draggedId || draggedId === row.node.id || !onMove) {
        return;
      }
      if (row.node.is_dir) {
        onMove({ dragIds: [draggedId], parentId: row.node.id, index: 0 });
      } else if (!disableDropOnFile && row.parentId) {
        onMove({ dragIds: [draggedId], parentId: row.parentId, index: 0 });
      }
      setDraggedId(null);
      setDropTargetId(null);
    },
    [disableDropOnFile, draggedId, onMove],
  );

  const measuredItems = virtualizer.getVirtualItems();
  const virtualItems =
    measuredItems.length > 0
      ? measuredItems
      : rows.map((_, index) => ({ index, start: index * ROW_HEIGHT, key: `fallback-${index}` }));

  return (
    <div
      ref={parentRef}
      role="tree"
      tabIndex={0}
      onKeyDown={handleKeyDown}
      onFocus={() => {
        if (rows.length > 0 && focusedIndex === 0) {
          virtualizer.scrollToIndex(0);
        }
      }}
      style={{ height, overflow: 'auto' }}
      className="relative"
    >
      <div style={{ height: `${Math.max(virtualizer.getTotalSize(), rows.length * ROW_HEIGHT)}px`, position: 'relative' }}>
        {virtualItems.map((virtualItem) => {
          const row = rows[virtualItem.index];
          if (!row) {
            return null;
          }
          const isFocused = virtualItem.index === focusedIndex;
          const isOpen = expanded.has(row.node.id);
          const style: React.CSSProperties = {
            position: 'absolute',
            top: 0,
            left: 0,
            width: '100%',
            height: `${ROW_HEIGHT}px`,
            transform: `translateY(${virtualItem.start}px)`,
            paddingLeft: `${row.depth * INDENT + 8}px`,
          };
          const dragHandleProps: React.HTMLAttributes<HTMLDivElement> = {
            draggable: Boolean(onMove),
            onDragStart: (event) => {
              setDraggedId(row.node.id);
              event.dataTransfer?.setData('text/plain', row.node.id);
              if (event.dataTransfer) {
                event.dataTransfer.effectAllowed = 'move';
              }
            },
            onDragEnd: () => {
              setDraggedId(null);
              setDropTargetId(null);
            },
            onDragOver: (event) => {
              if (!draggedId || draggedId === row.node.id) {
                return;
              }
              if (row.node.is_dir || !disableDropOnFile) {
                event.preventDefault();
                setDropTargetId(row.node.id);
              }
            },
            onDragLeave: () => {
              if (dropTargetId === row.node.id) {
                setDropTargetId(null);
              }
            },
            onDrop: (event) => {
              event.preventDefault();
              handleDrop(row);
            },
          };
          return (
            <div
              key={row.node.id}
              role="treeitem"
              aria-level={row.depth + 1}
              aria-expanded={row.node.is_dir && row.hasChildren ? isOpen : undefined}
              aria-selected={isFocused}
              tabIndex={-1}
              style={style}
              onClick={() => {
                setFocusedIndex(virtualItem.index);
                if (row.node.is_dir && row.hasChildren && activateDirectories) {
                  toggleRow(row.node.id);
                } else {
                  onActivate(row.node);
                }
              }}
              onKeyDown={(event) => {
                if (event.key !== ' ' && event.key !== 'Enter') {
                  return;
                }
                event.preventDefault();
                event.stopPropagation();
                setFocusedIndex(virtualItem.index);
                if (row.node.is_dir && row.hasChildren && activateDirectories) {
                  toggleRow(row.node.id);
                } else {
                  onActivate(row.node);
                }
              }}
            >
              {renderRow({
                node: row.node,
                depth: row.depth,
                isOpen,
                isFocused,
                style: { width: '100%' },
                dragHandleProps,
                toggle: () => toggleRow(row.node.id),
              })}
            </div>
          );
        })}
      </div>
    </div>
  );
}
