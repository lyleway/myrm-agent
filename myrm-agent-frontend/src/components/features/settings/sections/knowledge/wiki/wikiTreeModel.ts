/**
 * [INPUT]
 * - services/wikiService::TreeNode (POS: Wiki 树节点数据)
 *
 * [OUTPUT]
 * - WikiTreeApi / FlatTreeRow / flattenWikiTree / visibleFolderRows: 虚拟 Wiki 树共享模型与扁平化工具。
 *
 * [POS]
 * 替代 react-arborist 的 TreeApi 与树模型：按展开集合把层级树展开成带深度的扁平列表，供虚拟滚动渲染。
 */
import type { TreeNode } from '@/services/wikiService';

export interface WikiTreeFocusedNode {
  id: string;
  data: TreeNode;
}

export interface WikiTreeApi {
  focusedNode: WikiTreeFocusedNode | null;
  open: (id: string) => void;
}

export interface FlatTreeRow {
  node: TreeNode;
  depth: number;
  parentId: string | null;
  hasChildren: boolean;
}

function matchesQuery(node: TreeNode, term: string): boolean {
  if (!term) {
    return true;
  }
  return node.name.toLowerCase().includes(term) || node.id.toLowerCase().includes(term);
}

export function flattenWikiTree(
  nodes: TreeNode[],
  expanded: ReadonlySet<string>,
  query = '',
): FlatTreeRow[] {
  const term = query.trim().toLowerCase();
  const rows: FlatTreeRow[] = [];

  if (term) {
    const collectMatches = (items: TreeNode[]) => {
      for (const node of items) {
        if (matchesQuery(node, term)) {
          rows.push({ node, depth: 0, parentId: null, hasChildren: Boolean(node.children?.length) });
        }
        if (node.children?.length) {
          collectMatches(node.children);
        }
      }
    };
    collectMatches(nodes);
    return rows;
  }

  const walk = (items: TreeNode[], depth: number, parentId: string | null) => {
    for (const node of items) {
      const hasChildren = Boolean(node.children?.length);
      rows.push({ node, depth, parentId, hasChildren });
      if (hasChildren && expanded.has(node.id) && node.children) {
        walk(node.children, depth + 1, node.id);
      }
    }
  };
  walk(nodes, 0, null);
  return rows;
}

export function flattenFolderTree(nodes: TreeNode[], depth = 0, rows: FlatTreeRow[] = []): FlatTreeRow[] {
  for (const node of nodes) {
    if (!node.is_dir) {
      continue;
    }
    rows.push({ node, depth, parentId: null, hasChildren: Boolean(node.children?.length) });
    if (node.children?.length) {
      flattenFolderTree(node.children, depth + 1, rows);
    }
  }
  return rows;
}
