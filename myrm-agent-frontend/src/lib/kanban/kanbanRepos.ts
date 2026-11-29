/**
 * [INPUT]
 * - @/lib/api::ApiError (POS: carries the backend `ErrorDetail[]` of a rejected request)
 *
 * [OUTPUT]
 * - parseRepoLines: the folders of a one-folder-per-line text, blanks dropped
 * - repoIssueMessageKey: which `kanban.repoIssue.*` message explains a refused working folder or repository list
 *
 * [POS]
 * The add-task form takes the repositories of a task as one folder per line. This turns that text into the list the
 * server takes, and reads the server's refusal of a folder back into a message the user can act on; the server judges
 * every folder, so nothing here decides what a valid one is.
 */

import { ApiError } from '@/lib/api';

export type RepoIssueMessageKey = 'tooMany' | 'needsFolder' | 'overlapping' | 'notADirectory' | 'notAbsolute';

/** Backend `ErrorDetail.field` values naming a folder of the task whose refusal the kanban copy explains. */
const REPO_FIELDS: ReadonlySet<string> = new Set(['extra_repos', 'workspace_path']);

/** Backend `ErrorDetail.issue` values that have a dedicated message; any other refusal keeps the caller's generic one. */
const MESSAGE_KEY_BY_ISSUE: ReadonlyMap<string, RepoIssueMessageKey> = new Map([
  ['too_many', 'tooMany'],
  ['needs_working_folder', 'needsFolder'],
  ['overlapping_repos', 'overlapping'],
  ['not_a_directory', 'notADirectory'],
  ['not_absolute', 'notAbsolute'],
]);

export function parseRepoLines(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

export function repoIssueMessageKey(error: unknown): RepoIssueMessageKey | null {
  if (!(error instanceof ApiError)) {
    return null;
  }
  for (const detail of error.details) {
    if (detail.field && REPO_FIELDS.has(detail.field)) {
      const key = MESSAGE_KEY_BY_ISSUE.get(detail.issue);
      if (key) {
        return key;
      }
    }
  }
  return null;
}
