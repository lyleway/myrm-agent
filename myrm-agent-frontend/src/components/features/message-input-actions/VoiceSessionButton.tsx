/**
 * [INPUT]
 * - @/hooks/voice/useVoiceSession::useVoiceSession (POS: Full-duplex voice session orchestrator with PTT screen context)
 * - @/hooks/voice/voiceDeviceSettings::voiceDeviceSettings (POS: Voice settings shared with the settings pages)
 * - @/components/features/voice/VoiceSessionOverlay (POS: Full-screen voice session UI)
 * - @/store/useChatStore::useChatStore (POS: Chat state bus)
 *
 * [OUTPUT]
 * - VoiceSessionButton: Trigger button for full-duplex voice session with overlay.
 *
 * [POS]
 * Voice session trigger. Renders a mic-session button that opens VoiceSessionOverlay,
 * bridging useVoiceSession with the chat store for message sending and TTS playback.
 * Supports audio_only, agent_bridge, openai_realtime, and gemini_live modes; announces
 * voice background task completion via the voice-bg-done event across all modes. The remote
 * controls of the pet surface (toggle / interrupt / replay, state broadcast) belong to
 * useVoiceSession alone: a second listener here would act on the same event twice.
 */

'use client';

import { Headset as HeadsetIcon } from 'lucide-react';
import { memo, useCallback, useEffect, useRef, useState } from 'react';

import { cn } from '@/lib/utils/classnameUtils';
import { useTranslations } from 'next-intl';
import { useVoiceSession, type VoiceSessionMode } from '@/hooks/voice/useVoiceSession';
import VoiceSessionOverlay from '@/components/features/voice/VoiceSessionOverlay';
import VoiceBubble from '@/components/features/voice/VoiceBubble';
import { isStopCommand } from '@/hooks/voice/voiceCommands';
import { VOICE_SETTING_KEYS, voiceDeviceSettings } from '@/hooks/voice/voiceDeviceSettings';
import Tooltip from '@/components/features/settings/Tooltip';
import useChatStore from '@/store/useChatStore';

// A record over the mode type, so a mode added to the type cannot be left out of what settings may save.
const VOICE_MODES: Record<VoiceSessionMode, true> = {
  audio_only: true,
  agent_bridge: true,
  openai_realtime: true,
  gemini_live: true,
};

function isVoiceMode(value: string | null): value is VoiceSessionMode {
  return value !== null && Object.hasOwn(VOICE_MODES, value);
}

function resolveVoiceMode(): VoiceSessionMode {
  const stored = voiceDeviceSettings.read(VOICE_SETTING_KEYS.mode);
  if (isVoiceMode(stored)) {
    return stored;
  }
  return voiceDeviceSettings.read(VOICE_SETTING_KEYS.agentBridge) === 'true' ? 'agent_bridge' : 'audio_only';
}

interface VoiceSessionButtonProps {
  disabled?: boolean;
  keyterms?: string[];
}

const VoiceSessionButton = memo(({ disabled = false, keyterms }: VoiceSessionButtonProps) => {
  const t = useTranslations('voiceSession');
  const sendMessage = useChatStore((s) => s.sendMessage);
  const setVisionFrames = useChatStore((s) => s.setVisionFrames);
  const chatId = useChatStore((s) => s.chatId);
  const agentId = useChatStore((s) => s.agentConfig?.agentId);

  const [voiceEnabled, setVoiceEnabled] = useState(false);
  const [fullDuplex, setFullDuplex] = useState(true);
  const [voiceMode, setVoiceMode] = useState<VoiceSessionMode>('audio_only');

  useEffect(() => {
    const syncSettings = () => {
      setVoiceEnabled(voiceDeviceSettings.read(VOICE_SETTING_KEYS.sessionEnabled) === 'true');
      setFullDuplex(voiceDeviceSettings.read(VOICE_SETTING_KEYS.fullDuplex) !== 'false');
      setVoiceMode(resolveVoiceMode());
    };
    syncSettings();
    return voiceDeviceSettings.subscribe(syncSettings);
  }, []);

  const handleSendMessage = useCallback(
    (text: string, visionFrames?: string[]) => {
      if (!text.trim()) {
        return;
      }

      if (visionFrames?.length) {
        const dataUrls = visionFrames.map((base64) =>
          base64.startsWith('data:') ? base64 : `data:image/jpeg;base64,${base64}`,
        );
        setVisionFrames(dataUrls);
      }

      void sendMessage(text);
    },
    [sendMessage, setVisionFrames],
  );

  const voice = useVoiceSession({
    enabled: voiceEnabled,
    autoSend: true,
    onSendMessage: handleSendMessage,
    keyterms,
    fullDuplex,
    mode: voiceMode,
    agentId: agentId ?? undefined,
    chatId: chatId ?? undefined,
  });
  const { speakResponse, stopSession } = voice;

  const lastAssistantRef = useRef<string | null>(null);
  const messages = useChatStore((s) => s.messages);
  const loading = useChatStore((s) => s.loading);

  // In audio_only mode: watch messages store for assistant replies → TTS.
  // Non-audio_only modes stream agent audio via WebRTC/WS, so watch-TTS would
  // double-announce voice background completions alongside voice-bg-done.
  // voice_bg_done_ messages are announced via the voice-bg-done event below
  // (concise title + safe queue), so they are skipped here.
  useEffect(() => {
    if (voiceMode !== 'audio_only') {
      return;
    }
    if (!voice.isActive || loading) {
      return;
    }

    const lastMsg = messages[messages.length - 1];
    if (!lastMsg || lastMsg.role !== 'assistant') {
      return;
    }
    if (lastMsg.messageId?.startsWith('voice_bg_done_')) {
      return;
    }

    const content = lastMsg.content;
    if (content && content !== lastAssistantRef.current && content.length > 10) {
      lastAssistantRef.current = content;
      voice.speakResponse(content);
    }
  }, [messages, loading, voice, voiceMode]);

  // Announce voice background task completion via TTS in all voice modes.
  // When the agent is mid-utterance (agent_bridge), defer until it stops speaking.
  const pendingAnnounceRef = useRef<string[]>([]);
  useEffect(() => {
    if (!voice.isActive) {
      return;
    }

    const handleVoiceBgDone = (e: Event) => {
      const detail = (e as CustomEvent<{ title?: string; message?: string; chat_id?: string }>).detail;
      if (!detail?.chat_id || !chatId || detail.chat_id !== chatId) {
        return;
      }
      const text = detail.title || detail.message;
      if (!text) {
        return;
      }
      if (voice.sessionState === 'speaking') {
        pendingAnnounceRef.current.push(text);
        return;
      }
      speakResponse(text, { queue: true });
    };

    window.addEventListener('voice-bg-done', handleVoiceBgDone);
    return () => window.removeEventListener('voice-bg-done', handleVoiceBgDone);
  }, [voiceMode, voice.isActive, speakResponse, voice.sessionState, chatId]);

  // Flush deferred announcements once the agent stops speaking.
  useEffect(() => {
    if (pendingAnnounceRef.current.length === 0 || voice.sessionState === 'speaking') {
      return;
    }
    const pending = pendingAnnounceRef.current;
    pendingAnnounceRef.current = [];
    for (const text of pending) {
      speakResponse(text, { queue: true });
    }
  }, [voice.sessionState, speakResponse]);

  const [bubbleMinimized, setBubbleMinimized] = useState(false);

  // Spoken stop command ends the hands-free session (exact match only).
  const stopFiredRef = useRef(false);
  useEffect(() => {
    if (!voice.isActive) {
      stopFiredRef.current = false;
      setBubbleMinimized(false);
    }
  }, [voice.isActive]);
  useEffect(() => {
    if (voice.isActive && !stopFiredRef.current && isStopCommand(voice.interimText)) {
      stopFiredRef.current = true;
      stopSession();
    }
  }, [voice.isActive, voice.interimText, stopSession]);

  const handleToggle = useCallback(() => {
    if (voice.isActive) {
      voice.stopSession();
    } else {
      voice.startSession();
    }
  }, [voice]);

  if (!voiceEnabled) {
    return null;
  }

  return (
    <>
      <Tooltip content={voice.isActive ? t('stopSession') : t('startSession')}>
        <button
          type="button"
          onClick={handleToggle}
          disabled={disabled}
          className={cn(
            'relative flex items-center justify-center w-8 h-8 rounded-full transition duration-200',
            voice.isActive
              ? 'bg-primary/15 dark:bg-primary/20 text-primary hover:bg-primary/25 dark:hover:bg-primary/30'
              : 'bg-background dark:bg-muted/60 hover:bg-border dark:hover:bg-muted/80 text-foreground/70 hover:text-foreground',
            disabled && 'opacity-50 cursor-not-allowed',
          )}
          aria-label={voice.isActive ? t('stopSession') : t('startSession')}
        >
          <HeadsetIcon size={16} />
          {voice.isActive && (
            <span className="absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full bg-green-500 animate-pulse" />
          )}
        </button>
      </Tooltip>

      <VoiceSessionOverlay
        isOpen={voice.isActive && !bubbleMinimized}
        sessionState={voice.sessionState}
        audioLevel={voice.audioLevel}
        interimText={voice.interimText}
        onClose={voice.stopSession}
        onInterrupt={voice.interruptTTS}
        onMinimize={() => setBubbleMinimized(true)}
        agentResponseText={voice.agentResponseText}
        agentToolName={voice.agentToolName}
        isAgentBridge={voiceMode === 'agent_bridge'}
        voiceMode={voiceMode}
        liveNotes={voice.liveNotes.snapshot}
      />
      <VoiceBubble
        visible={voice.isActive && bubbleMinimized}
        sessionState={voice.sessionState}
        statusText={voice.agentToolName || voice.interimText}
        speaking={voice.sessionState === 'speaking'}
        onExpand={() => setBubbleMinimized(false)}
      />
    </>
  );
});

VoiceSessionButton.displayName = 'VoiceSessionButton';

export default VoiceSessionButton;
