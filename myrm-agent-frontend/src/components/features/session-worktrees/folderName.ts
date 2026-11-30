/**
 * [INPUT]
 * - (none: a pure function)
 *
 * [OUTPUT]
 * - folderName: the last folder of a path, in either separator
 *
 * [POS]
 * What the copies panel calls a repository: the name of its folder, which is what the person knows it by.
 */

export function folderName(path: string): string {
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? path;
}
