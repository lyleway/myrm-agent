import { useCallback, useState } from 'react';
import { ChatItem, updateChatTitle, deleteChat, exportChat } from '@/services/chat';
import { restoreChat } from '@/services/chatTrash';
import { revealChatArtifacts } from '@/services/file';
import {
  copyAsMarkdown,
  downloadAsHtml,
  downloadAsJson,
  downloadAsMarkdown,
  getExportLang,
  printChat,
} from '@/lib/utils/chat-export';
import { desktopBridge } from '@/lib/desktopBridge';
import { buildIdeDeepLink, type IdeHandoffTarget } from '@/lib/ide-handoff';
import useChatStore from '@/store/useChatStore';
import { toast } from '@/hooks/shared/useToast';
import type { useTranslations } from 'use-intl';
import { useChatShareActions } from './useChatShareActions';

/** Applies `update` to the history as it is now, not as it was when the action started: requests take time. */
function editHistory(update: (items: ChatItem[]) => ChatItem[]): void {
  const { chatHistoryItems, setChatHistoryItems } = useChatStore.getState();
  setChatHistoryItems(update(chatHistoryItems));
}

export function useChatActions(t: ReturnType<typeof useTranslations>) {
  const [renameId, setRenameId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [deletingChatId, setDeletingChatId] = useState<string | null>(null);
  const [exportingId, setExportingId] = useState<string | null>(null);
  const [automationDialogOpen, setAutomationDialogOpen] = useState(false);
  const [automationChatId, setAutomationChatId] = useState<string | null>(null);
  const [automationChatTitle, setAutomationChatTitle] = useState<string | null>(null);
  const [handoffDialogOpen, setHandoffDialogOpen] = useState(false);
  const [handoffChatId, setHandoffChatId] = useState<string | null>(null);
  const [handoffChatTitle, setHandoffChatTitle] = useState('');
  const [handoffChatSource, setHandoffChatSource] = useState<string | undefined>(undefined);
  const [revealingArtifactsChatId, setRevealingArtifactsChatId] = useState<string | null>(null);
  const [captureEvalDialogOpen, setCaptureEvalDialogOpen] = useState(false);
  const [captureEvalChatId, setCaptureEvalChatId] = useState<string | null>(null);
  const [captureEvalDatasetId, setCaptureEvalDatasetId] = useState('default');
  const [captureEvalLoading, setCaptureEvalLoading] = useState(false);

  const {
    shareDialogOpen,
    setShareDialogOpen,
    shareChatId,
    shareUrl,
    shareExpiresAt,
    shareRevoked,
    sharePasswordProtected,
    shareLoading,
    handleShare,
    handleShareCreate,
    handleShareRevoke,
  } = useChatShareActions(t);

  const handleOpenCaptureEval = useCallback((chatId: string) => {
    setCaptureEvalChatId(chatId);
    setCaptureEvalDatasetId('default');
    setCaptureEvalDialogOpen(true);
  }, []);

  const handleConfirmCaptureEval = useCallback(async () => {
    if (!captureEvalChatId) {
      return;
    }
    setCaptureEvalLoading(true);
    try {
      const { evalService } = await import('@/services/eval');
      await evalService.captureEvalCaseFromChat(captureEvalChatId, {
        dataset_id: captureEvalDatasetId,
      });
      toast({
        title: t('chat.captureEvalCase.success'),
        description: t('chat.captureEvalCase.successDesc'),
      });
      setCaptureEvalDialogOpen(false);
    } catch (error) {
      console.error('Failed to capture eval case:', error);
      toast({
        title: t('chat.captureEvalCase.error'),
        description: error instanceof Error ? error.message : t('common.unknownError'),
        variant: 'destructive',
      });
    } finally {
      setCaptureEvalLoading(false);
    }
  }, [captureEvalChatId, captureEvalDatasetId, t]);

  const pinChat = useChatStore((state) => state.pinChat);
  const unpinChat = useChatStore((state) => state.unpinChat);

  const handleRename = (chat: ChatItem) => {
    setRenameId(chat.id);
    setRenameValue(chat.title);
  };

  const handleRenameSubmit = async (chatId: string) => {
    try {
      await updateChatTitle(chatId, renameValue);
      editHistory((items) => items.map((chat) => (chat.id === chatId ? { ...chat, title: renameValue } : chat)));
      setRenameId(null);
      setRenameValue('');
    } catch (error) {
      console.error('Failed to rename chat:', error);
      setRenameId(null);
      setRenameValue('');
    }
  };

  const handleRenameCancel = () => {
    setRenameId(null);
    setRenameValue('');
  };

  const handleDeleteClick = (chatId: string) => {
    setDeletingChatId(chatId);
    setDeleteDialogOpen(true);
  };

  const handleDeleteConfirm = async () => {
    if (!deletingChatId) {
      return;
    }

    const chatIdToDelete = deletingChatId;
    try {
      await deleteChat(chatIdToDelete);
      const removedChat = useChatStore.getState().chatHistoryItems.find((chat) => chat.id === chatIdToDelete);
      editHistory((items) => items.filter((chat) => chat.id !== chatIdToDelete));

      toast(t('chat.deleteChat.movedToTrash'), {
        description: t('chat.deleteChat.undoHint'),
        action: {
          label: t('chat.deleteChat.undo'),
          onClick: () => {
            restoreChat(chatIdToDelete)
              .then(() => {
                if (removedChat) {
                  editHistory((items) =>
                    items.some((chat) => chat.id === removedChat.id) ? items : [removedChat, ...items],
                  );
                }
              })
              .catch(() => {
                toast({ title: t('chat.deleteChat.undoFailed'), variant: 'destructive' });
              });
          },
        },
      });
    } catch (error) {
      console.error('Failed to delete chat:', error);
      const errorMessage = error instanceof Error ? error.message : t('common.unknownError');
      toast({
        title: t('chat.deleteChat.error'),
        description: errorMessage,
        variant: 'destructive',
      });
      throw error;
    } finally {
      setDeletingChatId(null);
    }
  };

  const handleExport = useCallback(
    async (chatId: string, mode: 'markdown' | 'json' | 'copy' | 'html' | 'print') => {
      setExportingId(chatId);
      try {
        const data = await exportChat(chatId);
        if (data.messages.length === 0) {
          toast({ title: t('chat.exportChat.noMessages'), variant: 'default' });
          return;
        }
        const successTitle = data.redacted
          ? t('chat.exportChat.successRedacted') || t('chat.exportChat.success')
          : t('chat.exportChat.success');
        const copySuccessTitle = data.redacted
          ? t('chat.exportChat.copySuccessRedacted') || t('chat.exportChat.copySuccess')
          : t('chat.exportChat.copySuccess');

        switch (mode) {
          case 'markdown':
            downloadAsMarkdown(data);
            toast({ title: successTitle, variant: 'default' });
            break;
          case 'json':
            downloadAsJson(data);
            toast({ title: successTitle, variant: 'default' });
            break;
          case 'html': {
            const isDark = document.documentElement.classList.contains('dark');
            await downloadAsHtml(data, isDark ? 'dark' : 'light', getExportLang());
            toast({ title: successTitle, variant: 'default' });
            break;
          }
          case 'print': {
            const printDark = document.documentElement.classList.contains('dark');
            await printChat(data, printDark ? 'dark' : 'light', getExportLang());
            break;
          }
          case 'copy':
            await copyAsMarkdown(data);
            toast({ title: copySuccessTitle, variant: 'default' });
            break;
        }
      } catch (error) {
        console.error('Export chat failed:', error);
        toast({
          title: t('chat.exportChat.error'),
          description: error instanceof Error ? error.message : t('common.unknownError'),
          variant: 'destructive',
        });
      } finally {
        setExportingId(null);
      }
    },
    [t],
  );

  const handleOpenInIDE = useCallback(
    async (chatId: string, target: IdeHandoffTarget) => {
      setExportingId(chatId);
      try {
        const data = await exportChat(chatId);
        if (data.messages.length === 0) {
          toast({ title: t('chat.exportChat.noMessages'), variant: 'default' });
          return;
        }
        await copyAsMarkdown(data);
        await desktopBridge.openExternal(buildIdeDeepLink(target));
        toast({ title: t('chat.ideHandoff.copiedReady'), variant: 'default' });
      } catch (error) {
        console.error('Open in IDE failed:', error);
        toast({
          title: t('chat.ideHandoff.failed'),
          description: error instanceof Error ? error.message : t('common.unknownError'),
          variant: 'destructive',
        });
      } finally {
        setExportingId(null);
      }
    },
    [t],
  );

  const handlePin = useCallback(
    async (chatId: string) => {
      try {
        await pinChat(chatId);
      } catch (e) {
        toast({
          title: t('chat.pin.error'),
          description: e instanceof Error ? e.message : t('common.unknownError'),
          variant: 'destructive',
        });
      }
    },
    [pinChat, t],
  );

  const handleUnpin = useCallback(
    async (chatId: string) => {
      try {
        await unpinChat(chatId);
      } catch (e) {
        toast({
          title: t('chat.unpin.error'),
          description: e instanceof Error ? e.message : t('common.unknownError'),
          variant: 'destructive',
        });
      }
    },
    [unpinChat, t],
  );

  const handleCreateAutomation = useCallback((chatId: string, chatTitle: string) => {
    setAutomationChatId(chatId);
    setAutomationChatTitle(chatTitle);
    setAutomationDialogOpen(true);
  }, []);

  const handleHandoff = useCallback((chatId: string, chatTitle: string, source?: string) => {
    setHandoffChatId(chatId);
    setHandoffChatTitle(chatTitle);
    setHandoffChatSource(source);
    setHandoffDialogOpen(true);
  }, []);

  const handleRevealArtifacts = useCallback(
    async (chatId: string) => {
      setRevealingArtifactsChatId(chatId);
      try {
        const res = await revealChatArtifacts(chatId);
        if (res.status === 'ok') {
          toast({ title: t('chat.revealArtifacts.success'), variant: 'default' });
        } else if (res.status === 'no_artifacts') {
          toast({ title: t('chat.revealArtifacts.noArtifacts'), variant: 'default' });
        } else if (res.status === 'missing_on_disk') {
          toast({ title: t('chat.revealArtifacts.missingOnDisk'), variant: 'destructive' });
        } else {
          toast({ title: t('chat.revealArtifacts.error'), variant: 'destructive' });
        }
      } catch (error) {
        console.error('Failed to reveal artifacts:', error);
        toast({
          title: t('chat.revealArtifacts.error'),
          description: error instanceof Error ? error.message : t('common.unknownError'),
          variant: 'destructive',
        });
      } finally {
        setRevealingArtifactsChatId(null);
      }
    },
    [t],
  );

  return {
    renameId,
    renameValue,
    setRenameValue,
    deleteDialogOpen,
    setDeleteDialogOpen,
    exportingId,
    automationDialogOpen,
    setAutomationDialogOpen,
    automationChatId,
    automationChatTitle,
    handoffDialogOpen,
    setHandoffDialogOpen,
    handoffChatId,
    handoffChatTitle,
    handoffChatSource,
    handleRename,
    handleRenameSubmit,
    handleRenameCancel,
    handleDeleteClick,
    handleDeleteConfirm,
    handleExport,
    handleOpenInIDE,
    handlePin,
    handleUnpin,
    handleCreateAutomation,
    handleHandoff,
    handleShare,
    handleShareCreate,
    handleShareRevoke,
    handleRevealArtifacts,
    revealingArtifactsChatId,
    captureEvalDialogOpen,
    setCaptureEvalDialogOpen,
    captureEvalChatId,
    captureEvalDatasetId,
    setCaptureEvalDatasetId,
    captureEvalLoading,
    handleOpenCaptureEval,
    handleConfirmCaptureEval,
    shareDialogOpen,
    setShareDialogOpen,
    shareChatId,
    shareUrl,
    shareExpiresAt,
    shareRevoked,
    sharePasswordProtected,
    shareLoading,
  };
}
