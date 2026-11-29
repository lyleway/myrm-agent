import { describe, expect, it } from 'vitest';
import { ApiError } from '@/lib/api';
import { parseRepoLines, repoIssueMessageKey } from '../kanbanRepos';

const refused = (field: string, issue: string) => new ApiError('refused', 40001, [{ field, issue }]);

describe('parseRepoLines', () => {
  it('takes one folder per line, trimmed, in the order typed', () => {
    expect(parseRepoLines('  /work/api \n/work/web\n\t/work/docs  ')).toEqual(['/work/api', '/work/web', '/work/docs']);
  });

  it('drops blank lines and reads Windows line endings', () => {
    expect(parseRepoLines('/work/api\r\n\r\n   \r\n/work/web\r\n')).toEqual(['/work/api', '/work/web']);
  });

  it('is empty for text with no folder in it', () => {
    expect(parseRepoLines('')).toEqual([]);
    expect(parseRepoLines(' \n \r\n')).toEqual([]);
  });

  it('keeps a repeated folder, since the server is the one that judges a list', () => {
    expect(parseRepoLines('/work/api\n/work/api')).toEqual(['/work/api', '/work/api']);
  });
});

describe('repoIssueMessageKey', () => {
  it.each([
    ['too_many', 'tooMany'],
    ['needs_working_folder', 'needsFolder'],
    ['overlapping_repos', 'overlapping'],
    ['not_a_directory', 'notADirectory'],
    ['not_absolute', 'notAbsolute'],
  ])('explains %s on the repository list', (issue, key) => {
    expect(repoIssueMessageKey(refused('extra_repos', issue))).toBe(key);
  });

  it('explains a working folder that is missing or not a full path', () => {
    expect(repoIssueMessageKey(refused('workspace_path', 'not_a_directory'))).toBe('notADirectory');
    expect(repoIssueMessageKey(refused('workspace_path', 'not_absolute'))).toBe('notAbsolute');
  });

  it('leaves a too-broad or protected folder to the shared folder copy', () => {
    expect(repoIssueMessageKey(refused('extra_repos', 'too_broad'))).toBeNull();
    expect(repoIssueMessageKey(refused('extra_repos', 'dangerous'))).toBeNull();
  });

  it('ignores an issue reported for another field', () => {
    expect(repoIssueMessageKey(refused('title', 'too_many'))).toBeNull();
  });

  it('ignores errors that are not API errors or carry no details', () => {
    expect(repoIssueMessageKey(new Error('too_many'))).toBeNull();
    expect(repoIssueMessageKey(new ApiError('plain'))).toBeNull();
    expect(repoIssueMessageKey(undefined)).toBeNull();
  });

  it('finds the repository refusal among several details', () => {
    const error = new ApiError('refused', 40001, [
      { field: 'title', issue: 'required' },
      { field: 'extra_repos', issue: 'overlapping_repos' },
    ]);
    expect(repoIssueMessageKey(error)).toBe('overlapping');
  });
});
