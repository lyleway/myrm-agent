'use client';

import React, { useMemo, useSyncExternalStore } from 'react';
import { useTranslations } from 'next-intl';
import {
  BarChart3,
  BookMarked,
  Brain,
  CalendarDays,
  CheckCircle2,
  Compass,
  Cpu,
  FileSpreadsheet,
  FileText,
  GraduationCap,
  HeartPulse,
  Lightbulb,
  ListTodo,
  MapPin,
  Newspaper,
  PenLine,
  PenTool,
  Plane,
  Presentation,
  Radar,
  Salad,
  Search,
  Target,
  Timer,
  TrendingUp,
  Users,
  Workflow,
  Zap,
  type LucideIcon,
} from 'lucide-react';
import useChatStore from '@/store/useChatStore';
import type { ActionMode } from '@/store/chat/types';
import { cn } from '@/lib/utils/classnameUtils';

type TimeSlot = 'morning' | 'afternoon' | 'evening' | 'night';

const POOL_SIZE = 12;
const TIME_POOL_SIZE = 4;
const DISPLAY_COUNT = 4;

const PROMPT_ICONS: Record<string, LucideIcon> = {
  fast_0: Search,
  fast_1: Salad,
  fast_2: Lightbulb,
  fast_3: Newspaper,
  fast_4: Compass,
  fast_5: GraduationCap,
  fast_6: HeartPulse,
  fast_7: BookMarked,
  fast_8: MapPin,
  fast_9: Timer,
  fast_10: Cpu,
  fast_11: FileText,
  agent_0: Presentation,
  agent_1: PenTool,
  agent_2: PenLine,
  agent_3: CalendarDays,
  agent_4: Zap,
  agent_5: BarChart3,
  agent_6: Target,
  agent_7: Plane,
  agent_8: FileSpreadsheet,
  agent_9: Radar,
  agent_10: TrendingUp,
  agent_11: Users,
  agent_pptx: Presentation,
  time_morning_0: Target,
  time_morning_1: ListTodo,
  time_morning_2: Newspaper,
  time_morning_3: Users,
  time_afternoon_0: Presentation,
  time_afternoon_1: TrendingUp,
  time_afternoon_2: BarChart3,
  time_afternoon_3: Cpu,
  time_evening_0: CheckCircle2,
  time_evening_1: Brain,
  time_evening_2: CalendarDays,
  time_evening_3: BookMarked,
  time_night_0: Workflow,
  time_night_1: Timer,
  time_night_2: FileText,
  time_night_3: PenTool,
};

const SUPPORTED_MODES: ActionMode[] = ['fast', 'agent'];

function getCurrentTimeSlot(): TimeSlot {
  const hour = new Date().getHours();
  if (hour >= 6 && hour < 12) {
    return 'morning';
  }
  if (hour >= 12 && hour < 18) {
    return 'afternoon';
  }
  if (hour >= 18 && hour < 24) {
    return 'evening';
  }
  return 'night';
}

/** Slots are six hours wide, so re-reading the clock once a minute keeps the recommendation current. */
const CLOCK_TICK_MS = 60_000;

/** Until the viewer's clock is read, the cards are laid out from this set but hidden, so they keep their place. */
const LAYOUT_SLOT: TimeSlot = 'morning';

function subscribeToClock(onTick: () => void): () => void {
  const timer = setInterval(onTick, CLOCK_TICK_MS);
  return () => clearInterval(timer);
}

/** The server and a hydrating client cannot know the viewer's time of day; null keeps their markup identical. */
function getServerTimeSlot(): TimeSlot | null {
  return null;
}

function hashSeed(seed: string): number {
  let hash = 2166136261;
  for (let i = 0; i < seed.length; i++) {
    hash ^= seed.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function stablePick<T>(items: T[], count: number, seed: string): T[] {
  const shuffled = [...items];
  let state = hashSeed(seed);
  for (let i = shuffled.length - 1; i > 0; i--) {
    state = (Math.imul(state, 1103515245) + 12345) >>> 0;
    const j = state % (i + 1);
    [shuffled[i], shuffled[j]] = [shuffled[j], shuffled[i]];
  }
  return shuffled.slice(0, count);
}

const SamplePrompts = React.memo(() => {
  const t = useTranslations('chat');
  const actionMode = useChatStore((state) => state.actionMode);
  const setInputMessage = useChatStore((state) => state.setInputMessage);
  const agentConfig = useChatStore((state) => state.agentConfig);

  const currentTimeSlot = useSyncExternalStore<TimeSlot | null>(
    subscribeToClock,
    getCurrentTimeSlot,
    getServerTimeSlot,
  );

  const clockKnown = currentTimeSlot !== null;
  const effectiveSlot: TimeSlot = currentTimeSlot ?? LAYOUT_SLOT;
  const mode = SUPPORTED_MODES.includes(actionMode) ? actionMode : 'agent';

  const prompts = useMemo(() => {
    const pickSeed = `${mode}:${agentConfig?.agentId ?? agentConfig?.presetId ?? 'default'}:${effectiveSlot}`;

    if (agentConfig?.suggestionPrompts && agentConfig.suggestionPrompts.length > 0) {
      const agentPrompts = agentConfig.suggestionPrompts.map((text, i) => ({
        key: `agent_custom_${i}`,
        text,
        Icon: PROMPT_ICONS[`agent_${i % POOL_SIZE}`],
      }));
      return stablePick(agentPrompts, DISPLAY_COUNT, `${pickSeed}:custom`);
    }

    return Array.from({ length: TIME_POOL_SIZE }, (_, i) => {
      const key = `time_${effectiveSlot}_${i}`;
      return {
        key,
        text: t(`samplePrompts.${key}`),
        Icon: PROMPT_ICONS[key],
      };
    });
  }, [mode, t, agentConfig?.agentId, agentConfig?.presetId, agentConfig?.suggestionPrompts, effectiveSlot]);

  return (
    <div className="flex w-full flex-col animate-in fade-in duration-500">
      {/* Prompts Cards: a swipeable row on phones (the next card peeks in, and the row bleeds through EmptyChat's
          px-4 gutter to reach the screen edge), an airy 2x2 grid from sm up. The server and the hydrating client
          cannot tell which slot to recommend, so the row keeps its place but stays invisible until the clock is read. */}
      <div
        className={cn(
          '-mx-4 flex snap-x snap-mandatory scroll-pl-4 gap-2.5 overflow-x-auto scrollbar-hide px-4 transition-opacity duration-300 motion-reduce:transition-none sm:mx-0 sm:grid sm:snap-none sm:grid-cols-2 sm:overflow-visible sm:px-0',
          !clockKnown && 'invisible opacity-0',
        )}
      >
        {prompts.map(({ key, text, Icon }) => (
          <button
            key={key}
            type="button"
            onClick={() => setInputMessage(text)}
            className="group flex w-[78%] min-h-[44px] shrink-0 snap-start items-start gap-2.5 px-3.5 py-2.5 sm:w-auto sm:shrink rounded-xl border border-border/50 bg-card/70
                       hover:bg-card hover:border-border
                       transition-colors duration-200 motion-reduce:transition-none text-left cursor-pointer"
          >
            <Icon className="w-4 h-4 mt-0.5 shrink-0 text-muted-foreground group-hover:text-primary transition-colors motion-reduce:transition-none" />
            <span className="text-sm text-muted-foreground group-hover:text-foreground transition-colors motion-reduce:transition-none line-clamp-2">
              {text}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
});

SamplePrompts.displayName = 'SamplePrompts';

export default SamplePrompts;
