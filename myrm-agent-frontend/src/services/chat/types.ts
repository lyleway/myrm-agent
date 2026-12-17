// ---------------------------------------------------------------------------
// Chat list contract: list item, pagination and the history response
// ---------------------------------------------------------------------------

export interface ChatItem {
  id: string;
  title: string;
  firstMessage: string;
  lastMessage: string;
  actionMode: string;
  source: string;
  isCompacted?: boolean;
  isPinned?: boolean;
  pinOrder?: number;
  projectId?: string | null;
  tags?: string[];
  updatedAt: Date;
  createdAt: Date;
}

export interface PaginationInfo {
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
  has_next: boolean;
  has_prev: boolean;
}

export interface ChatHistoryResponse {
  items: ChatItem[];
  pagination: PaginationInfo;
}
