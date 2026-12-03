import { API_BASE_URL, apiRequest } from '@/lib/api';

export const grantSessionAccessRoot = async (
  chatId: string,
  path: string,
  writable: boolean = true,
  label?: string,
): Promise<{
  session_access_roots: Array<{
    path: string;
    writable: boolean;
    label?: string;
    source?: string;
  }>;
}> => {
  return apiRequest(`/chats/${chatId}/session-access-roots`, {
    method: 'POST',
    body: JSON.stringify({ path, writable, label }),
  });
};

export const revokeSessionAccessRoot = async (
  chatId: string,
  path: string,
): Promise<{
  session_access_roots: Array<{
    path: string;
    writable: boolean;
    label?: string;
    source?: string;
  }>;
}> => {
  return apiRequest(`/chats/${chatId}/session-access-roots`, {
    method: 'PATCH',
    body: JSON.stringify({ path }),
  });
};

export interface DirectoryEntry {
  name: string;
  path: string;
  is_dir: boolean;
}

export interface BrowseResult {
  current: string;
  parent: string | null;
  entries: DirectoryEntry[];
}

/**
 * Browse directories on the server for workspace selection
 */
export const browseDirectories = async (path: string = '~'): Promise<BrowseResult> => {
  const params = new URLSearchParams({ path });
  return apiRequest(`/files/browse?${params}`);
};

// ---------------------------------------------------------------------------
// Workspace file browser API
// ---------------------------------------------------------------------------

export interface FileEntry {
  name: string;
  path: string;
  type: 'file' | 'directory';
  size: number | null;
  mtime: string | null;
  is_text: boolean | null;
  children: FileEntry[] | null;
}

export interface FileTreeResult {
  root: string;
  entries: FileEntry[];
  truncated: boolean;
}

/**
 * Browse workspace directory files with metadata (for file browser UI)
 */
export const browseWorkspaceFiles = async (path: string, depth: number = 2): Promise<FileTreeResult> => {
  const params = new URLSearchParams({ path, depth: String(depth) });
  return apiRequest(`/files/browse/files?${params}`);
};

export interface WorkspaceFileSearchResult {
  name: string;
  path: string;
  relative_path: string;
  size: number | null;
}

export interface WorkspaceFileSearchResponse {
  results: WorkspaceFileSearchResult[];
  total: number;
}

/**
 * Fuzzy file-name search over a whole workspace, independent of how deep the file tree was loaded.
 * Silent: the caller shows its own failure state instead of the global error toast.
 */
export const searchWorkspaceFiles = async (
  workspace: string,
  query: string,
  limit: number = 50,
): Promise<WorkspaceFileSearchResponse> => {
  const params = new URLSearchParams({ q: query, workspace, limit: String(limit) });
  return apiRequest(`/files/browse/search?${params}`, { silent: true });
};

/** Register server-side workspace directory watch for SSE auto-refresh. */
export const registerWorkspaceWatch = async (workspace: string): Promise<{ workspace: string }> => {
  return apiRequest('/files/browse/watch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workspace }),
  });
};

/** Release server-side workspace directory watch registration. */
export const unregisterWorkspaceWatch = async (workspace: string): Promise<{ workspace: string }> => {
  const params = new URLSearchParams({ workspace });
  return apiRequest(`/files/browse/watch?${params}`, { method: 'DELETE' });
};

/**
 * Get workspace file content URL for preview or download
 */
export const getWorkspaceFileContentUrl = (filePath: string, workspace: string, download: boolean = false): string => {
  const params = new URLSearchParams({ path: filePath, workspace });
  if (download) {
    params.set('download', 'true');
  }
  return `${API_BASE_URL}/files/browse/content?${params}`;
};

// ---------------------------------------------------------------------------
// Workspace file write operations API
// ---------------------------------------------------------------------------

export interface WorkspaceUploadResult {
  uploaded_count: number;
  files: Array<{ name: string; path: string; size: number }>;
}

export const uploadToWorkspace = async (
  workspace: string,
  files: File[],
  targetDir: string = '',
  onProgress?: (percent: number) => void,
): Promise<WorkspaceUploadResult> => {
  const formData = new FormData();
  files.forEach((f) => formData.append('files', f));

  const params = new URLSearchParams({ workspace });
  if (targetDir) {
    params.set('target_dir', targetDir);
  }

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_BASE_URL}/files/browse/upload?${params}`);
    xhr.withCredentials = true;

    if (onProgress) {
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) {
          onProgress(Math.round((e.loaded / e.total) * 100));
        }
      };
    }

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          const res = JSON.parse(xhr.responseText);
          resolve(res.data);
        } catch {
          reject(new Error('Invalid server response'));
        }
      } else {
        reject(new Error(xhr.responseText || `Upload failed: ${xhr.status}`));
      }
    };
    xhr.onerror = () => reject(new Error('Network error during upload'));
    xhr.send(formData);
  });
};

export const mkdirInWorkspace = async (workspace: string, path: string): Promise<{ path: string; name: string }> => {
  return apiRequest('/files/browse/mkdir', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workspace, path }),
  });
};

export const renameInWorkspace = async (
  workspace: string,
  path: string,
  newName: string,
): Promise<{ old_name: string; new_name: string; path: string }> => {
  return apiRequest('/files/browse/rename', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workspace, path, new_name: newName }),
  });
};

export const moveInWorkspace = async (
  workspace: string,
  source: string,
  targetDir: string,
): Promise<{ name: string; old_path: string; new_path: string }> => {
  return apiRequest('/files/browse/move', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workspace, source, target_dir: targetDir }),
  });
};

export const deleteInWorkspace = async (
  workspace: string,
  path: string,
): Promise<{ deleted: string; type: string }> => {
  const params = new URLSearchParams({ workspace, path });
  return apiRequest(`/files/browse/delete?${params}`, { method: 'DELETE' });
};
