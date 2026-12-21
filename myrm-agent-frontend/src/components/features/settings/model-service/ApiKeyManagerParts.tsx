'use client';

/**
 * [INPUT] @/components/primitives/tooltip (POS: 状态徽标的悬浮说明)
 * [OUTPUT] RemarkPopover: Key 备注编辑浮层；HealthBadge / KeyHealthState: 单把 Key 的连通性徽标及其状态；NewApiKeyForm: 新增密钥表单，自己持有草稿；isExternalSecretRef: 密钥值是否是外部密钥引用
 * [POS] ApiKeyManager 的展示部件：连通性探测与各把 Key 的健康状态由 ApiKeyManager 持有；备注输入与新增密钥的草稿各由对应部件自己持有。
 */

import { memo, useState, useRef, useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { Check, X, RefreshCw, Loader2, Plus, ShieldCheck } from 'lucide-react';
import { cn } from '@/lib/utils/classnameUtils';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/primitives/tooltip';

type KeyHealthStatus = 'unchecked' | 'checking' | 'valid' | 'invalid';

export interface KeyHealthState {
  status: KeyHealthStatus;
  error?: string;
  latencyMs?: number;
}

export const isExternalSecretRef = (key: string): boolean => {
  const trimmed = key.trim();
  return trimmed.startsWith('op://') || trimmed.startsWith('bw://') || trimmed.startsWith('bws://');
};

export const RemarkPopover = memo<{
  remark: string;
  onSave: (remark: string) => void;
  onClose: () => void;
}>(({ remark, onSave, onClose }) => {
  const [value, setValue] = useState(remark);
  const inputRef = useRef<HTMLInputElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target as Node)) {
        onClose();
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [onClose]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter') {
      onSave(value);
    } else if (e.key === 'Escape') {
      onClose();
    }
  };

  return (
    <div
      ref={popoverRef}
      className="absolute top-full left-0 mt-1 z-50 p-3 bg-popover border border-border rounded-lg shadow-lg min-w-[200px] animate-in fade-in-0 zoom-in-95 duration-150"
    >
      <div className="flex items-center gap-2">
        <input
          ref={inputRef}
          type="text"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={handleKeyDown}
          className="flex-1 text-sm bg-background border border-border rounded-full px-2 py-1.5 focus:outline-none focus:ring-2 focus:ring-primary/30"
        />
        <button
          onClick={() => onSave(value)}
          className="p-1.5 text-primary hover:bg-primary/10 rounded-full transition-colors"
        >
          <Check className="w-3.5 h-3.5" />
        </button>
        <button
          onClick={onClose}
          className="p-1.5 text-muted-foreground hover:bg-accent rounded-full transition-colors"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
});
RemarkPopover.displayName = 'RemarkPopover';

export const HealthBadge = memo<{ health: KeyHealthState; onRetry?: () => void }>(({ health, onRetry }) => {
  const t = useTranslations('settings.modelService');

  if (health.status === 'unchecked') {
    return null;
  }

  if (health.status === 'checking') {
    return <Loader2 className="w-3.5 h-3.5 animate-spin text-muted-foreground flex-shrink-0" />;
  }

  if (health.status === 'valid') {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="flex items-center gap-1 text-xs text-green-600 dark:text-green-400 flex-shrink-0">
            <Check className="w-3 h-3" />
            {health.latencyMs !== null && health.latencyMs !== undefined && `${health.latencyMs}ms`}
          </span>
        </TooltipTrigger>
        <TooltipContent>{t('keyVerified')}</TooltipContent>
      </Tooltip>
    );
  }

  return (
    <div className="flex items-center gap-1 flex-shrink-0">
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="text-xs text-destructive-text truncate max-w-[120px]">
            {health.error || t('keyInvalid')}
          </span>
        </TooltipTrigger>
        <TooltipContent>{health.error || t('keyInvalid')}</TooltipContent>
      </Tooltip>
      {onRetry && (
        <button
          onClick={onRetry}
          className="p-0.5 text-muted-foreground hover:text-primary transition-colors"
          title={t('retryVerify')}
        >
          <RefreshCw className="w-3 h-3" />
        </button>
      )}
    </div>
  );
});
HealthBadge.displayName = 'HealthBadge';

/**
 * 新增密钥的表单。展开状态与输入的密钥明文都只属于创建它的那家供应商：调用方以供应商 id 作 `key` 渲染本组件，
 * 切换供应商时草稿随组件一起丢弃，上一家的密钥不会出现在下一家的表单里、被「添加」存到下一家名下。
 */
export const NewApiKeyForm = memo<{ onAdd: (key: string) => void }>(({ onAdd }) => {
  const t = useTranslations('settings.modelService');
  const [isAdding, setIsAdding] = useState(false);
  const [draft, setDraft] = useState('');

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const key = draft.trim();
    if (!key) {
      return;
    }
    onAdd(key);
    setDraft('');
    setIsAdding(false);
  };

  if (!isAdding) {
    return (
      <button
        onClick={() => setIsAdding(true)}
        className="w-full flex items-center justify-center gap-2 px-4 py-4 rounded-xl border border-dashed border-border hover:border-primary/50 hover:bg-primary/5 text-muted-foreground hover:text-primary transition-all"
      >
        <Plus className="w-[18px] h-[18px]" />
        <span className="text-sm font-medium">{t('addKey')}</span>
      </button>
    );
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="p-5 rounded-xl border border-dashed border-primary/50 bg-primary/5 space-y-5"
    >
      <div className="space-y-4">
        <label className="text-sm font-medium text-foreground block">{t('apiKeyPlaceholder')}</label>
        <input
          type="text"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={t('apiKeyInputPlaceholder')}
          className="w-full px-4 py-3 text-sm bg-background border border-border rounded-xl focus:outline-none focus:ring-2 focus:ring-primary/30"
          autoComplete="new-password"
        />
        <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <ShieldCheck className="w-3.5 h-3.5 text-emerald-500 dark:text-emerald-400" />
          <span>{isExternalSecretRef(draft) ? t('externalSecretDesc') : t('apiKeySecurityHint')}</span>
        </div>
      </div>
      <div className="flex gap-3">
        <button
          type="submit"
          disabled={!draft.trim()}
          className={cn(
            'flex-1 flex items-center justify-center gap-2 px-4 py-3 rounded-xl text-sm font-semibold transition-all',
            draft.trim()
              ? 'bg-primary text-primary-foreground hover:bg-primary/90 shadow-lg shadow-primary/20'
              : 'bg-muted text-muted-foreground cursor-not-allowed',
          )}
        >
          <Plus className="w-4 h-4" />
          {t('addKey')}
        </button>
        <button
          type="button"
          onClick={() => {
            setIsAdding(false);
            setDraft('');
          }}
          className="px-4 py-3 rounded-xl text-sm font-medium text-muted-foreground hover:bg-accent transition-colors"
        >
          {t('cancel')}
        </button>
      </div>
    </form>
  );
});
NewApiKeyForm.displayName = 'NewApiKeyForm';
