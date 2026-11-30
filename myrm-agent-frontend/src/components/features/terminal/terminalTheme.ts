/**
 * [INPUT]
 * - @xterm/xterm::ITheme (type only; POS: the colour set an emulator draws with)
 *
 * [OUTPUT]
 * - Rgb, ColorReader: A resolved colour and a reader of the app's theme variables
 * - parseCssColor, toHex: Turn what a browser reports for a colour into numbers and a hex string
 * - ANSI_LIGHT, ANSI_DARK: The sixteen terminal colours of each theme
 * - buildTerminalTheme: Emulator theme from the app's surface, text and accent colours
 * - readTerminalTheme: The same, read from the theme variables in force around an element
 * - watchTerminalTheme: Reports the new theme when the page's theme changes the colours
 *
 * [POS]
 * Colours of the terminal view. The surface, text and accent follow the app theme (a custom theme included); the sixteen
 * ANSI colours are fixed per light/dark because programs choose them by number, and each is kept legible on the surface.
 */

import type { ITheme } from '@xterm/xterm';

export interface Rgb {
  r: number;
  g: number;
  b: number;
}

/** Reads a theme variable (`--card`) as a colour; null when it is not a colour this module understands. */
export type ColorReader = (variable: string) => Rgb | null;

const HEX = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i;
const RGB_FUNCTION = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*(?:[/,]\s*([\d.]+%?)\s*)?\)$/i;
const SRGB_FUNCTION = /^color\(\s*srgb\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*(?:\/\s*([\d.]+%?)\s*)?\)$/i;

function channel(value: string, scale: number): number {
  return Math.min(255, Math.max(0, Math.round(Number(value) * scale)));
}

/** Nothing is drawn with a colour that is fully transparent, which is also what a variable that is not set resolves to. */
function isInvisible(alpha: string | undefined): boolean {
  return alpha !== undefined && parseFloat(alpha) === 0;
}

/**
 * The colour a browser reports for a computed colour: `rgb()` for a plain value, `color(srgb …)` for one mixed from
 * others. Anything else (a wide-gamut space) and a fully transparent colour are left to the caller's fallback rather
 * than guessed at.
 */
export function parseCssColor(value: string): Rgb | null {
  const text = value.trim();
  const hex = HEX.exec(text);
  if (hex) {
    const digits = hex[1].length === 3 ? [...hex[1]].map((digit) => digit + digit).join('') : hex[1];
    return {
      r: parseInt(digits.slice(0, 2), 16),
      g: parseInt(digits.slice(2, 4), 16),
      b: parseInt(digits.slice(4, 6), 16),
    };
  }
  const rgb = RGB_FUNCTION.exec(text);
  if (rgb) {
    return isInvisible(rgb[4]) ? null : { r: channel(rgb[1], 1), g: channel(rgb[2], 1), b: channel(rgb[3], 1) };
  }
  const srgb = SRGB_FUNCTION.exec(text);
  if (srgb) {
    return isInvisible(srgb[4])
      ? null
      : { r: channel(srgb[1], 255), g: channel(srgb[2], 255), b: channel(srgb[3], 255) };
  }
  return null;
}

export function toHex({ r, g, b }: Rgb): string {
  return `#${[r, g, b].map((part) => part.toString(16).padStart(2, '0')).join('')}`;
}

function withAlpha({ r, g, b }: Rgb, alpha: number): string {
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

interface BaseColors {
  surface: Rgb;
  ink: Rgb;
  accent: Rgb;
}

/** What the theme resolves to out of the box, for a variable a custom theme sets to a colour this module cannot read. */
const LIGHT_BASE: BaseColors = {
  surface: { r: 255, g: 255, b: 255 },
  ink: { r: 10, g: 10, b: 10 },
  accent: { r: 103, g: 153, b: 160 },
};
const DARK_BASE: BaseColors = {
  surface: { r: 24, g: 24, b: 24 },
  ink: { r: 251, g: 251, b: 248 },
  accent: { r: 107, g: 163, b: 170 },
};

/** Ink-on-light: every colour but `black` keeps at least 3:1 on the light surfaces, the seven normal ones 4.5:1. */
export const ANSI_LIGHT = {
  black: '#24292f',
  red: '#cf222e',
  green: '#116329',
  yellow: '#7d4e00',
  blue: '#0969da',
  magenta: '#8250df',
  cyan: '#1b7c83',
  white: '#6a737d',
  brightBlack: '#57606a',
  brightRed: '#a40e26',
  brightGreen: '#1a7f37',
  brightYellow: '#9a6700',
  brightBlue: '#0550ae',
  brightMagenta: '#6639ba',
  brightCyan: '#136f7a',
  brightWhite: '#6e7781',
} as const;

export const ANSI_DARK = {
  black: '#484f58',
  red: '#ff7b72',
  green: '#3fb950',
  yellow: '#d29922',
  blue: '#58a6ff',
  magenta: '#bc8cff',
  cyan: '#39c5cf',
  white: '#b1bac4',
  brightBlack: '#6e7681',
  brightRed: '#ffa198',
  brightGreen: '#56d364',
  brightYellow: '#e3b341',
  brightBlue: '#79c0ff',
  brightMagenta: '#d2a8ff',
  brightCyan: '#56d4dd',
  brightWhite: '#f0f6fc',
} as const;

export function buildTerminalTheme(read: ColorReader, dark: boolean): ITheme {
  const base = dark ? DARK_BASE : LIGHT_BASE;
  const surface = read('--card') ?? base.surface;
  const ink = read('--foreground') ?? base.ink;
  const accent = read('--primary') ?? base.accent;
  return {
    background: toHex(surface),
    foreground: toHex(ink),
    cursor: toHex(accent),
    cursorAccent: toHex(surface),
    selectionBackground: withAlpha(accent, 0.32),
    selectionInactiveBackground: withAlpha(accent, 0.18),
    ...(dark ? ANSI_DARK : ANSI_LIGHT),
  };
}

/**
 * The theme in force around `host`: the variables are read where the terminal will be drawn, not on the page root. A
 * variable that is not set would make the probe inherit the text colour, so it is given a transparent fallback that
 * `parseCssColor` refuses.
 */
export function readTerminalTheme(host: HTMLElement): ITheme {
  const probe = document.createElement('span');
  probe.style.display = 'none';
  host.appendChild(probe);
  const read: ColorReader = (variable) => {
    probe.style.color = `var(${variable}, transparent)`;
    return parseCssColor(getComputedStyle(probe).color);
  };
  try {
    return buildTerminalTheme(read, host.closest('.dark') !== null);
  } finally {
    probe.remove();
  }
}

/** The page attributes a theme switch changes: the `dark` class, and the variables a custom theme sets inline. */
const THEME_ATTRIBUTES = ['class', 'style', 'data-theme'];

/**
 * Calls `onChange` with the new theme when the page's theme changes the colours around `host`. Re-colouring redraws the
 * whole screen, so an attribute change that leaves the colours as they were is not reported. Returns the way to stop.
 */
export function watchTerminalTheme(host: HTMLElement, shown: ITheme, onChange: (theme: ITheme) => void): () => void {
  let shownKey = JSON.stringify(shown);
  const observer = new MutationObserver(() => {
    const next = readTerminalTheme(host);
    const nextKey = JSON.stringify(next);
    if (nextKey !== shownKey) {
      shownKey = nextKey;
      onChange(next);
    }
  });
  observer.observe(document.documentElement, { attributes: true, attributeFilter: THEME_ATTRIBUTES });
  return () => observer.disconnect();
}
