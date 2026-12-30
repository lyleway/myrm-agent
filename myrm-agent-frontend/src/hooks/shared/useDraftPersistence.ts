/**
 * [INPUT]
 * - browser localStorage (POS: per-chat composer draft storage)
 *
 * [OUTPUT]
 * - useDraftPersistence: restore, debounce-save, clear a composer draft
 * - flushPendingDraftPersistence: write every pending composer draft immediately before window release
 *
 * [POS]
 * 输入框草稿本地持久化 Hook。正常输入防抖落盘；桌面主窗口关闭到托盘前由释放握手同步调用
 * flushPendingDraftPersistence，把尚在防抖窗口里的文字立即写入 localStorage，不丢最后一个字。
 */

import { useEffect, useRef, useState } from 'react';

const DRAFT_KEY_PREFIX = 'myrm_draft_';
const MAX_DRAFTS = 20;

interface DraftData {
  content: string;
  timestamp: number;
}

const pendingDraftFlushers = new Set<() => void>();

/** 主窗口释放前把所有尚未落盘的输入框草稿立即写入 localStorage。 */
export function flushPendingDraftPersistence(): void {
  for (const flush of [...pendingDraftFlushers]) {
    try {
      flush();
    } catch {
      // 单个输入框的存储失败不阻塞其余草稿落盘
    }
  }
}

function writeDraftToStorage(storageKey: string, value: string): void {
  if (typeof window === 'undefined' || !storageKey) {
    return;
  }
  const draftKey = `${DRAFT_KEY_PREFIX}${storageKey}`;
  if (!value.trim()) {
    localStorage.removeItem(draftKey);
    return;
  }
  localStorage.setItem(draftKey, JSON.stringify({ content: value, timestamp: Date.now() }));
  try {
    const allKeys = Object.keys(localStorage).filter((key) => key.startsWith(DRAFT_KEY_PREFIX));
    if (allKeys.length <= MAX_DRAFTS) {
      return;
    }
    const drafts = allKeys.map((key) => {
      try {
        return { key, ...(JSON.parse(localStorage.getItem(key) || '{}') as DraftData) };
      } catch {
        return { key, timestamp: 0 };
      }
    });
    drafts.sort((a, b) => (a.timestamp || 0) - (b.timestamp || 0));
    for (const draft of drafts.slice(0, allKeys.length - MAX_DRAFTS)) {
      localStorage.removeItem(draft.key);
    }
  } catch {
    // 忽略容量控制时的错误，避免阻塞主流程
  }
}

/**
 * 草稿持久化 Hook
 *
 * 负责将输入框的内容实时防抖保存到 localStorage 中，并提供恢复和清理功能。
 * 包含 LRU (Least Recently Used) 淘汰机制，防止 localStorage 溢出。
 */
export const useDraftPersistence = (storageKey: string | null | undefined, value: string, delay: number = 500) => {
  const [initialDraft, setInitialDraft] = useState<string | null>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const latestRef = useRef({ storageKey, value });

  // 1. 挂载时恢复草稿
  useEffect(() => {
    if (typeof window === 'undefined' || !storageKey) {
      setInitialDraft(null);
      return;
    }

    const draftKey = `${DRAFT_KEY_PREFIX}${storageKey}`;
    const savedDraft = localStorage.getItem(draftKey);

    if (savedDraft) {
      try {
        const parsed = JSON.parse(savedDraft) as DraftData;
        if (
          parsed &&
          typeof parsed.content === 'string' &&
          parsed.content.trim() !== '' &&
          parsed.content !== 'undefined'
        ) {
          setInitialDraft(parsed.content);
        } else {
          setInitialDraft(null);
        }
      } catch {
        localStorage.removeItem(draftKey);
        setInitialDraft(null);
      }
    } else {
      setInitialDraft(null);
    }
  }, [storageKey]);

  // 2. 监听值变化并防抖保存
  useEffect(() => {
    latestRef.current = { storageKey, value };
    if (typeof window === 'undefined' || !storageKey) {
      return;
    }
    if (timeoutRef.current) {
      clearTimeout(timeoutRef.current);
    }
    timeoutRef.current = setTimeout(() => {
      timeoutRef.current = null;
      writeDraftToStorage(storageKey, value);
    }, delay);
    return () => {
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
      }
    };
  }, [storageKey, value, delay]);

  // 3. 主窗口释放前立即落盘当前值，不等待防抖计时器
  useEffect(() => {
    const flush = () => {
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
      const latest = latestRef.current;
      if (latest.storageKey) {
        writeDraftToStorage(latest.storageKey, latest.value);
      }
    };
    pendingDraftFlushers.add(flush);
    return () => {
      pendingDraftFlushers.delete(flush);
    };
  }, []);

  // 4. 提供手动清理草稿的方法（例如发送成功后）
  const clearDraft = () => {
    if (typeof window !== 'undefined' && storageKey) {
      localStorage.removeItem(`${DRAFT_KEY_PREFIX}${storageKey}`);
    }
  };

  return { initialDraft, clearDraft };
};
