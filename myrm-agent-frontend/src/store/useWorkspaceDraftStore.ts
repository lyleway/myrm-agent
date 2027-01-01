/**
 * [INPUT]
 * - zustand::create (POS: lightweight state)
 * - WorkspaceTextSnapshot, WorkspaceTextWritten from @/services/workspaceText (POS: what a file held when it was
 *   read, and what a save returned)
 *
 * [OUTPUT]
 * - useWorkspaceDraftStore: the unsaved text kept for each workspace file, with `keep` / `drop` / `saved`
 * - keptDraft: the draft kept for one file
 * - latestDraftIn: the draft of a workspace that was edited last
 * - exportWorkspaceDraftsForRelease / restoreWorkspaceDraftsFromRelease: save before releasing the desktop window, restore on recreation
 * - WorkspaceDraft: unsaved text together with the file version it started from
 *
 * [POS]
 * Memory of workspace-file edits that outlives the editor showing them, so leaving a file, closing the drawer or
 * switching chats never costs the user their text. A draft lives in memory during the page; only the explicit
 * desktop window-release handshake snapshots it to local storage and the recreated main window restores it.
 * While any draft exists the browser asks before the page is closed or reloaded. A draft is kept exactly while its
 * text differs from the file; saving, discarding or typing the file's text back forgets it.
 */

import { create } from 'zustand';
import type { WorkspaceTextSnapshot, WorkspaceTextWritten } from '@/services/workspaceText';

export interface WorkspaceDraft {
  workspace: string;
  path: string;
  /** What the file held when the text last matched it: the version a save of this text is made against. */
  base: WorkspaceTextSnapshot;
  text: string;
  /** When the text last changed; the Files tab reopens the draft of its workspace that was edited last. */
  editedAt: number;
}

interface WorkspaceDraftState {
  drafts: Readonly<Record<string, WorkspaceDraft>>;
  /** Keeps `text` as unsaved against `base`; the same text and base again leave the store untouched. */
  keep: (workspace: string, path: string, base: WorkspaceTextSnapshot, text: string) => void;
  /** Forgets the draft of a file: it was saved, thrown away, or replaced by the file as it is now. */
  drop: (workspace: string, path: string) => void;
  /**
   * A save finished: the kept text is forgotten when it is what was written, and otherwise (typed on while the save
   * ran) continues from the written version, so its own save is not mistaken for someone else's change.
   */
  saved: (
    workspace: string,
    path: string,
    text: string,
    written: Pick<WorkspaceTextWritten, 'version' | 'size'>,
  ) => void;
}

const draftKey = (workspace: string, path: string): string => `${workspace}\0${path}`;

const RELEASE_DRAFT_KEY = 'myrm_workspace_drafts_release_v1';

function withDraft(
  drafts: WorkspaceDraftState['drafts'],
  key: string,
  draft: WorkspaceDraft | null,
): WorkspaceDraftState['drafts'] {
  const others = Object.fromEntries(Object.entries(drafts).filter(([other]) => other !== key));
  return draft ? { ...others, [key]: draft } : others;
}

export const useWorkspaceDraftStore = create<WorkspaceDraftState>((set) => ({
  drafts: {},

  keep: (workspace, path, base, text) =>
    set((state) => {
      const kept = state.drafts[draftKey(workspace, path)];
      if (kept?.base === base && kept.text === text) {
        return state;
      }
      return {
        drafts: withDraft(state.drafts, draftKey(workspace, path), {
          workspace,
          path,
          base,
          text,
          editedAt: Date.now(),
        }),
      };
    }),

  drop: (workspace, path) =>
    set((state) =>
      draftKey(workspace, path) in state.drafts
        ? { drafts: withDraft(state.drafts, draftKey(workspace, path), null) }
        : state,
    ),

  saved: (workspace, path, text, written) =>
    set((state) => {
      const key = draftKey(workspace, path);
      const kept = state.drafts[key];
      if (!kept) {
        return state;
      }
      const base: WorkspaceTextSnapshot = { ...kept.base, content: text, version: written.version, size: written.size };
      return { drafts: withDraft(state.drafts, key, kept.text === text ? null : { ...kept, base }) };
    }),
}));


function isWorkspaceSnapshot(value: unknown): value is WorkspaceTextSnapshot {
  if (!value || typeof value !== 'object') {
    return false;
  }
  const snapshot = value as Record<string, unknown>;
  return (
    typeof snapshot.path === 'string' &&
    typeof snapshot.name === 'string' &&
    typeof snapshot.content === 'string' &&
    typeof snapshot.version === 'string' &&
    typeof snapshot.size === 'number' &&
    typeof snapshot.editable === 'boolean' &&
    (snapshot.readonlyReason === null || typeof snapshot.readonlyReason === 'string') &&
    typeof snapshot.truncated === 'boolean'
  );
}

function isWorkspaceDraft(value: unknown): value is WorkspaceDraft {
  if (!value || typeof value !== 'object') {
    return false;
  }
  const draft = value as Record<string, unknown>;
  return (
    typeof draft.workspace === 'string' &&
    typeof draft.path === 'string' &&
    typeof draft.text === 'string' &&
    typeof draft.editedAt === 'number' &&
    isWorkspaceSnapshot(draft.base)
  );
}

/**
 * Snapshot in-memory drafts before the desktop window is released to the tray.
 * Returns `false` if unsaved drafts exist and persisting them to localStorage fails,
 * so the desktop host keeps the window alive instead of destroying unsaved edits.
 */
export function exportWorkspaceDraftsForRelease(): boolean {
  if (typeof window === 'undefined') {
    return true;
  }
  const drafts = Object.values(useWorkspaceDraftStore.getState().drafts);
  if (drafts.length === 0) {
    try {
      window.localStorage.removeItem(RELEASE_DRAFT_KEY);
    } catch {
      // No unsaved drafts exist in memory, so cleanup failure does not risk data loss.
    }
    return true;
  }
  try {
    window.localStorage.setItem(RELEASE_DRAFT_KEY, JSON.stringify(drafts));
    return true;
  } catch {
    return false;
  }
}

/** Restore drafts saved before the desktop window release; the snapshot is consumed once. */
export function restoreWorkspaceDraftsFromRelease(): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    const raw = window.localStorage.getItem(RELEASE_DRAFT_KEY);
    if (!raw) {
      return;
    }
    window.localStorage.removeItem(RELEASE_DRAFT_KEY);
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      return;
    }
    const restored: Record<string, WorkspaceDraft> = {};
    for (const item of parsed) {
      if (isWorkspaceDraft(item)) {
        restored[draftKey(item.workspace, item.path)] = item;
      }
    }
    if (Object.keys(restored).length === 0) {
      return;
    }
    useWorkspaceDraftStore.setState((state) => ({ drafts: { ...state.drafts, ...restored } }));
  } catch {
    try {
      window.localStorage.removeItem(RELEASE_DRAFT_KEY);
    } catch {
      // ignore storage access denial
    }
  }
}

export function keptDraft(workspace: string, path: string): WorkspaceDraft | undefined {
  return useWorkspaceDraftStore.getState().drafts[draftKey(workspace, path)];
}

export function latestDraftIn(workspace: string): WorkspaceDraft | undefined {
  let latest: WorkspaceDraft | undefined;
  for (const draft of Object.values(useWorkspaceDraftStore.getState().drafts)) {
    if (draft.workspace === workspace && (!latest || draft.editedAt > latest.editedAt)) {
      latest = draft;
    }
  }
  return latest;
}

/** Closing or reloading the page would lose every kept draft. */
function warnBeforeLeaving(event: BeforeUnloadEvent): void {
  event.preventDefault();
  event.returnValue = '';
}

if (typeof window !== 'undefined') {
  let warning = false;
  useWorkspaceDraftStore.subscribe((state) => {
    const hasDrafts = Object.keys(state.drafts).length > 0;
    if (hasDrafts === warning) {
      return;
    }
    warning = hasDrafts;
    if (hasDrafts) {
      window.addEventListener('beforeunload', warnBeforeLeaving);
    } else {
      window.removeEventListener('beforeunload', warnBeforeLeaving);
    }
  });
}
