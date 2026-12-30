/**
 * [INPUT]
 * - React、DOM CSS transition 与 pointer/touch 事件
 *
 * [OUTPUT]
 * - motion / AnimatePresence / MotionConfig 及 Variants 类型：兼容原 framer-motion 调用面的本地轻量动效层。
 *
 * [POS]
 * 用 CSS transition 执行 opacity/transform/尺寸/路径动画；AnimatePresence 仅在有 exit 时保留离场节点一小段时间，
 * MotionConfig 遵循系统 prefers-reduced-motion；不引入 framer-motion 运行时。
 */
import React, { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, ElementType, ReactNode } from 'react';

export type Variants = Record<string, Record<string, unknown> & { transition?: Transition }>;

interface Transition {
  duration?: number;
  delay?: number;
  ease?: string | readonly number[];
  staggerChildren?: number;
  delayChildren?: number;
  staggerDirection?: number;
}

interface StyleMotionProps {
  initial?: boolean | Record<string, unknown> | string;
  animate?: Record<string, unknown> | string;
  exit?: Record<string, unknown> | string;
  transition?: Transition;
  variants?: Variants;
  whileHover?: Record<string, unknown>;
  whileTap?: Record<string, unknown>;
  layout?: boolean;
  layoutId?: string;
  drag?: boolean | 'x' | 'y';
  dragConstraints?: unknown;
  dragElastic?: number;
  onDragEnd?: (event: MouseEvent | TouchEvent | PointerEvent, info: { offset: { x: number; y: number }; velocity: { x: number; y: number } }) => void;
  onAnimationComplete?: () => void;
  ref?: React.Ref<HTMLElement>;
  children?: ReactNode;
  style?: CSSProperties;
  className?: string;
}

export type MotionProps = StyleMotionProps &
  React.HTMLAttributes<HTMLElement> &
  React.ImgHTMLAttributes<HTMLImageElement> &
  React.SVGAttributes<SVGElement>;
type MotionComponent = (props: MotionProps) => React.ReactElement;

interface ReducedMotionContextValue {
  reducedMotion: 'always' | 'never' | 'user';
}

const ReducedMotionContext = createContext<ReducedMotionContextValue>({ reducedMotion: 'never' });
const VariantContext = createContext<{ name?: string; variants?: Variants }>({});

function resolveVariant(
  value: boolean | Record<string, unknown> | string | undefined,
  variants: Variants | undefined,
  inherited: { name?: string; variants?: Variants },
): Record<string, unknown> | undefined {
  if (value === false || value === undefined) {
    return typeof value === 'undefined' ? inherited.variants?.[inherited.name ?? ''] : undefined;
  }
  if (typeof value === 'string') {
    return variants?.[value] ?? inherited.variants?.[value];
  }
  if (typeof value === 'object') {
    return value;
  }
  return undefined;
}

function motionStyle(state: Record<string, unknown> | undefined, base: CSSProperties | undefined): CSSProperties {
  if (!state) {
    return { ...base };
  }
  const out: CSSProperties = { ...base };
  const transform: string[] = [];
  if (base?.transform && typeof base.transform === 'string') {
    transform.push(base.transform);
  }
  const x = typeof state.x === 'number' ? state.x : undefined;
  const y = typeof state.y === 'number' ? state.y : undefined;
  const scale = typeof state.scale === 'number' ? state.scale : undefined;
  const scaleY = typeof state.scaleY === 'number' ? state.scaleY : undefined;
  const rotate = typeof state.rotate === 'number' ? state.rotate : undefined;
  if (x !== undefined || y !== undefined) {
    transform.push(`translate(${x ?? 0}px, ${y ?? 0}px)`);
  }
  if (scale !== undefined || scaleY !== undefined) {
    transform.push(`scale(${scale ?? 1}, ${scaleY ?? (scale ?? 1)})`);
  }
  if (rotate !== undefined) {
    transform.push(`rotate(${rotate}deg)`);
  }
  if (transform.length > 0) {
    out.transform = transform.join(' ');
  }
  for (const key of ['opacity', 'height', 'width', 'strokeDasharray'] as const) {
    if (state[key] !== undefined) {
      (out as Record<string, unknown>)[key] = state[key];
    }
  }
  if (state.pathLength !== undefined) {
    out.strokeDasharray = '1';
    out.strokeDashoffset = 1 - Number(state.pathLength);
  }
  return out;
}

function transitionStyle(transition: Transition | undefined, reduced: boolean): CSSProperties {
  const duration = reduced ? 0 : (transition?.duration ?? 0.2);
  const delay = reduced ? 0 : (transition?.delay ?? 0);
  const ease = Array.isArray(transition?.ease)
    ? `cubic-bezier(${transition.ease.join(',')})`
    : transition?.ease ?? 'ease-out';
  return {
    transition: `opacity ${duration}s ${ease} ${delay}s, transform ${duration}s ${ease} ${delay}s, height ${duration}s ${ease} ${delay}s, width ${duration}s ${ease} ${delay}s, stroke-dasharray ${duration}s ${ease} ${delay}s, stroke-dashoffset ${duration}s ${ease} ${delay}s`,
  };
}

function prefersReducedMotion(setting: ReducedMotionContextValue['reducedMotion']): boolean {
  if (setting === 'always') {
    return true;
  }
  if (setting === 'never' || typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

interface PresenceContextValue {
  exiting: boolean;
}

const PresenceContext = createContext<PresenceContextValue>({ exiting: false });

function createMotionComponent(tag: string): MotionComponent {
  const Component = React.forwardRef<HTMLElement, MotionProps>(function MotionBase(props, ref) {
    const {
      initial,
      animate,
      exit,
      transition,
      variants,
      whileHover,
      whileTap,
      layout: _layout,
      layoutId: _layoutId,
      drag: _drag,
      dragConstraints: _dragConstraints,
      dragElastic: _dragElastic,
      onDragEnd: _onDragEnd,
      onAnimationComplete,
      style,
      ...rest
    } = props;
    const config = useContext(ReducedMotionContext);
    const inherited = useContext(VariantContext);
    const presence = useContext(PresenceContext);
    const reduced = prefersReducedMotion(config.reducedMotion);
    const [mounted, setMounted] = useState(false);
    const [hovered, setHovered] = useState(false);

    const durationSeconds = transition?.duration ?? 0.2;
    useEffect(() => {
      const id = requestAnimationFrame(() => setMounted(true));
      return () => cancelAnimationFrame(id);
    }, []);
    useEffect(() => {
      if (!onAnimationComplete) {
        return;
      }
      const timer = setTimeout(onAnimationComplete, durationSeconds * 1000);
      return () => clearTimeout(timer);
    }, [durationSeconds, onAnimationComplete]);

    const resolvedVariants = variants ?? inherited.variants;
    const inheritedName = typeof animate === 'string' ? animate : inherited.name;
    const exitState = presence.exiting ? resolveVariant(exit, resolvedVariants, inherited) : undefined;
    const animateState = hovered && whileHover
      ? { ...resolveVariant(animate, resolvedVariants, inherited), ...whileHover }
      : resolveVariant(animate, resolvedVariants, inherited);
    const initialState = initial === false ? animateState : resolveVariant(initial, resolvedVariants, inherited);
    const activeState = exitState ?? animateState;
    const currentState = mounted || initial === false ? activeState : (initialState ?? activeState);
    const css = {
      ...motionStyle(currentState, style),
      ...transitionStyle(exitState ? transition : ((animateState?.transition as Transition | undefined) ?? transition), reduced),
    };
    const domProps = { ...rest } as Record<string, unknown>;
    if (currentState?.pathLength !== undefined) {
      domProps.pathLength = 1;
    }

    const setRef = (node: HTMLElement | null) => {
      if (typeof ref === 'function') {
        ref(node);
      } else if (ref) {
        (ref as React.MutableRefObject<HTMLElement | null>).current = node;
      }
    };

    const Tag = tag as ElementType;
    return (
      <VariantContext.Provider value={{ name: inheritedName, variants: resolvedVariants }}>
        <Tag
          {...domProps}
          ref={setRef}
          style={css}
          onPointerEnter={(event: React.PointerEvent<HTMLElement>) => {
            if (whileHover) {
              setHovered(true);
            }
            rest.onPointerEnter?.(event);
          }}
          onPointerLeave={(event: React.PointerEvent<HTMLElement>) => {
            if (whileHover) {
              setHovered(false);
            }
            rest.onPointerLeave?.(event);
          }}
        />
      </VariantContext.Provider>
    );
  });
  Component.displayName = `motion.${tag}`;
  return Component as unknown as MotionComponent;
}

const MOTION_TAGS = ['div', 'img', 'circle', 'polyline', 'path', 'span', 'button', 'p', 'section'] as const;
type MotionTag = (typeof MOTION_TAGS)[number];

export const motion: Record<MotionTag, MotionComponent> = Object.fromEntries(
  MOTION_TAGS.map((tag) => [tag, createMotionComponent(tag)]),
) as Record<MotionTag, MotionComponent>;

interface PresenceChild {
  key: string;
  element: React.ReactElement;
  exiting: boolean;
}

const EXIT_FALLBACK_MS = 220;

export function AnimatePresence({
  children,
  mode: _mode,
}: {
  children?: ReactNode;
  mode?: 'sync' | 'wait' | 'popLayout';
  initial?: boolean;
}) {
  const latest = useMemo(() => React.Children.toArray(children).filter(React.isValidElement), [children]);
  const [rendered, setRendered] = useState<PresenceChild[]>(() =>
    latest.map((element, index) => ({ key: element.key ?? `p-${index}`, element, exiting: false })),
  );
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());

  useEffect(() => {
    setRendered((previous) => {
      const nextKeys = new Map<string, React.ReactElement>();
      latest.forEach((element, index) => nextKeys.set(element.key ?? `p-${index}`, element));
      const next: PresenceChild[] = latest.map((element, index) => {
        const key = element.key ?? `p-${index}`;
        return { key, element, exiting: false };
      });
      for (const old of previous) {
        if (nextKeys.has(old.key)) {
          continue;
        }
        const hasExit = Boolean((old.element.props as { exit?: unknown }).exit);
        if (!hasExit) {
          continue;
        }
        next.push({ key: old.key, element: old.element, exiting: true });
        if (!timers.current.has(old.key)) {
          const durationMs = EXIT_FALLBACK_MS;
          const timer = setTimeout(() => {
            timers.current.delete(old.key);
            setRendered((current) => current.filter((item) => item.key !== old.key));
          }, durationMs);
          timers.current.set(old.key, timer);
        }
      }
      return next;
    });
  }, [latest]);

  useEffect(() => () => {
    for (const timer of timers.current.values()) {
      clearTimeout(timer);
    }
  }, []);

  return (
    <>
      {rendered.map((item) => (
        <PresenceContext.Provider key={item.key} value={{ exiting: item.exiting }}>
          {item.element}
        </PresenceContext.Provider>
      ))}
    </>
  );
}

export function MotionConfig({
  reducedMotion = 'never',
  children,
}: {
  reducedMotion?: 'always' | 'never' | 'user';
  children?: ReactNode;
}) {
  return <ReducedMotionContext.Provider value={{ reducedMotion }}>{children}</ReducedMotionContext.Provider>;
}
