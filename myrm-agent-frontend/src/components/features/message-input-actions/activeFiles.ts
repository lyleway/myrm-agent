/**
 * [INPUT] ProgressItem[] (POS: 消息的工具进度步骤，items 里的文件项带 file_path / action_type / size_bytes / diff);
 *   workspaceRelativePath (POS: 工作区相对路径换算)。
 * [OUTPUT] collectActiveFiles：把一条消息的进度步骤归并成当前轮次触及的文件列表；同路径合并，同文件名跨路径（相对与绝对）再合并并择优保留 diff。
 *   formatBytes：文件大小的人读写法。ActiveFile：筹码数据。
 * [POS] ActiveFilesPanel 的纯逻辑层，不依赖 React 与 store，可直接单测。
 */
import { workspaceRelativePath } from '@/lib/utils/pathValidation';
import type { ProgressItem } from '@/store/chat/types';

// 提取文件扩展名
const getExtension = (filename: string) => {
  const parts = filename.split('.');
  return parts.length > 1 ? parts[parts.length - 1] : 'txt';
};

// 提取文件名
const getFilename = (path: string) => {
  const parts = path.split('/');
  return parts[parts.length - 1];
};

// 剥离工作区前缀，获取相对路径；不在工作区下的路径原样展示
const getRelativePath = (path: string, workspaceDir: string | null) =>
  (workspaceDir ? workspaceRelativePath(workspaceDir, path) : undefined) ?? path;

/** Prefer a "richer" unified diff when the same basename appears under multiple paths (relative vs absolute). */
function scoreUnifiedDiff(diff: string): number {
  let hasMinus = false;
  let hasPlus = false;
  for (const line of diff.split('\n')) {
    if (line.startsWith('-') && !line.startsWith('---')) {
      hasMinus = true;
    }
    if (line.startsWith('+') && !line.startsWith('+++')) {
      hasPlus = true;
    }
  }
  let score = 0;
  if (hasMinus && hasPlus) {
    score += 100;
  } else if (hasMinus || hasPlus) {
    score += 10;
  }
  if (diff.includes('@@')) {
    score += 5;
  }
  score += Math.min(diff.length, 500_000) / 50_000;
  return score;
}

function diffHasMinusAndPlusLines(diff: string): boolean {
  let hasMinus = false;
  let hasPlus = false;
  for (const line of diff.split('\n')) {
    if (line.startsWith('-') && !line.startsWith('---')) {
      hasMinus = true;
    }
    if (line.startsWith('+') && !line.startsWith('+++')) {
      hasPlus = true;
    }
    if (hasMinus && hasPlus) {
      return true;
    }
  }
  return false;
}

function pickBetterDiffSnapshot(
  left: { diff?: string; diff_truncated?: boolean; path: string },
  right: { diff?: string; diff_truncated?: boolean; path: string },
): { diff?: string; diff_truncated?: boolean; path: string } {
  if (!left.diff) {
    return { diff: right.diff, diff_truncated: right.diff_truncated, path: right.path };
  }
  if (!right.diff) {
    return { diff: left.diff, diff_truncated: left.diff_truncated, path: left.path };
  }
  const sl = scoreUnifiedDiff(left.diff);
  const sr = scoreUnifiedDiff(right.diff);
  if (sr > sl) {
    return { diff: right.diff, diff_truncated: right.diff_truncated, path: right.path };
  }
  if (sl > sr) {
    return { diff: left.diff, diff_truncated: left.diff_truncated, path: left.path };
  }
  const lm = diffHasMinusAndPlusLines(left.diff);
  const rm = diffHasMinusAndPlusLines(right.diff);
  if (lm && !rm) {
    return { diff: left.diff, diff_truncated: left.diff_truncated, path: left.path };
  }
  if (rm && !lm) {
    return { diff: right.diff, diff_truncated: right.diff_truncated, path: right.path };
  }
  return left.diff.length >= right.diff.length
    ? { diff: left.diff, diff_truncated: left.diff_truncated, path: left.path }
    : { diff: right.diff, diff_truncated: right.diff_truncated, path: right.path };
}

export interface ActiveFile {
  path: string;
  relativePath: string;
  filename: string;
  extension: string;
  action: string;
  lineRange?: string;
  sizeBytes?: number;
  diff?: string; // 差异内容
  diff_truncated?: boolean;
}

// 格式化文件大小
export const formatBytes = (bytes?: number) => {
  if (bytes === undefined || bytes === null) {
    return '';
  }
  if (bytes === 0) {
    return '0 B';
  }
  const k = 1024;
  const sizes = ['B', 'KB', 'MB', 'GB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
};

/** 当前轮次触及的文件，按文件名去重；同一路径的写操作覆盖读操作。 */
export function collectActiveFiles(progressSteps: ProgressItem[], workspaceDir: string | null): ActiveFile[] {
  const fileMap = new Map<string, ActiveFile>();

  // 遍历当前消息的进度步骤，提取工具调用中的文件操作
  progressSteps.forEach((step) => {
    if (Array.isArray(step.items)) {
      step.items.forEach((item: unknown) => {
        if (item && typeof item === 'object' && 'file_path' in item) {
          const typedItem = item as {
            file_path: string;
            line_range?: string;
            action_type?: string;
            size_bytes?: string;
            diff?: string;
            diff_truncated?: boolean;
          };
          const path = typedItem.file_path;

          // 记录操作类型 (优先使用后端传来的 action_type)
          let action = typedItem.action_type || 'reading';
          // 步骤没带 action_type 时，按工具名推断操作类型
          if (!typedItem.action_type) {
            if (step.tool_name === 'write_file' || step.tool_name === 'str_replace') {
              action = 'write';
            } else if (step.tool_name === 'list_files' || step.tool_name === 'glob') {
              action = 'search';
            } else {
              action = 'read';
            }
          }

          const existing = fileMap.get(path);
          if (!existing || action === 'write') {
            fileMap.set(path, {
              path,
              relativePath: getRelativePath(path, workspaceDir),
              filename: getFilename(path),
              extension: getExtension(path),
              action,
              lineRange: typedItem.line_range,
              sizeBytes: typedItem.size_bytes ? parseInt(typedItem.size_bytes, 10) : undefined,
              diff: typedItem.diff ?? existing?.diff,
              diff_truncated: typedItem.diff ? Boolean(typedItem.diff_truncated) : existing?.diff_truncated,
            });
          } else {
            // Update line range if reading again
            if (typedItem.line_range) {
              existing.lineRange = typedItem.line_range;
            }
            if (typedItem.diff) {
              existing.diff = typedItem.diff;
              existing.diff_truncated = Boolean(typedItem.diff_truncated);
            }
          }
        }
      });
    }
  });

  // TASKS_STEPS 的 file_path 与 FILE_DIFF 合成行的 path 可能分别是相对路径与绝对路径，
  // 按完整 path 聚集会得到多个筹码且 data-filename 相同；Playwright/用户可能点到无 diff 的项，
  // 在无 workspaceDir 时点击无效。按 basename 合并并保留任意一侧的 diff 与优先路径。
  const mergedByFilename = new Map<string, ActiveFile>();
  for (const file of fileMap.values()) {
    const prev = mergedByFilename.get(file.filename);
    if (!prev) {
      mergedByFilename.set(file.filename, { ...file });
      continue;
    }
    const picked = pickBetterDiffSnapshot(
      {
        diff: prev.diff,
        diff_truncated: prev.diff_truncated,
        path: prev.path,
      },
      {
        diff: file.diff,
        diff_truncated: file.diff_truncated,
        path: file.path,
      },
    );
    const pathForArtifact = picked.path;
    mergedByFilename.set(file.filename, {
      path: pathForArtifact,
      relativePath: getRelativePath(pathForArtifact, workspaceDir),
      filename: file.filename,
      extension: getExtension(pathForArtifact),
      action: file.action === 'write' || prev.action === 'write' ? 'write' : file.action,
      lineRange: file.lineRange || prev.lineRange,
      sizeBytes: file.sizeBytes ?? prev.sizeBytes,
      diff: picked.diff,
      diff_truncated: Boolean(picked.diff_truncated),
    });
  }

  return Array.from(mergedByFilename.values());
}
