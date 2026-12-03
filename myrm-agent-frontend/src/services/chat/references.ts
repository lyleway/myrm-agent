import { apiRequest } from '@/lib/api';
import type { MentionReferenceType } from '@/store/chat/types';

// ---------------------------------------------------------------------------
// Structured @ reference suggestion API
// ---------------------------------------------------------------------------

export type ReferenceSuggestionSource = 'workspace' | 'uploaded' | 'generated' | 'special' | 'agent' | 'wiki';
/** Memory-import provenance (`external:claude_code`, `external:codex`, ...) surfaces on prior-chat hits. */
export type ReferenceHistorySource = ReferenceSuggestionSource | `external:${string}`;
export type ReferenceSuggestionType =
  | 'workspace_file'
  | 'workspace_folder'
  | 'uploaded_file'
  | 'generated_file'
  | 'git_diff'
  | 'git_staged'
  | 'url'
  | 'agent'
  | 'wiki_concept'
  | 'prior_chat';

export interface ReferenceSuggestion {
  source: ReferenceHistorySource;
  reference_type: ReferenceSuggestionType;
  kind: 'file' | 'directory' | 'reference' | 'agent';
  label: string;
  basename: string;
  directory: string;
  relative_path: string | null;
  file_id: string | null;
  description: string | null;
  size: number | null;
  score_tier: string;
  score: number;
  match_ranges: Array<[number, number]>;
  avatar_url?: string;
  concept_name?: string | null;
}

export interface ReferenceSuggestResponse {
  results: ReferenceSuggestion[];
  total: number;
}

export interface MentionReferencePayload {
  type: Exclude<MentionReferenceType, 'agent'>;
  path?: string;
  file_id?: string;
  url?: string;
  label?: string;
  start_line?: number;
  end_line?: number;
  concept_name?: string;
  range?: string;
  content?: string;
}

export const suggestReferences = async (
  chatId: string,
  query: string,
  limit: number = 30,
  kind: 'any' | 'file' | 'directory' = 'any',
): Promise<ReferenceSuggestResponse> => {
  const params = new URLSearchParams({ chat_id: chatId, q: query, limit: String(limit), kind });
  return apiRequest(`/files/suggest?${params}`);
};
