/** @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ANSI_DARK,
  ANSI_LIGHT,
  buildTerminalTheme,
  parseCssColor,
  readTerminalTheme,
  toHex,
  watchTerminalTheme,
  type ColorReader,
  type Rgb,
} from '../terminalTheme';

/** WCAG relative luminance and contrast ratio, the measure the palettes are held to. */
function luminance({ r, g, b }: Rgb): number {
  const [lr, lg, lb] = [r, g, b].map((channel) => {
    const value = channel / 255;
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * lr + 0.7152 * lg + 0.0722 * lb;
}

function contrast(a: Rgb, b: Rgb): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

const rgb = (hex: string): Rgb => {
  const color = parseCssColor(hex);
  if (!color) {
    throw new Error(`not a colour: ${hex}`);
  }
  return color;
};

describe('parseCssColor', () => {
  it.each([
    ['#6799a0', { r: 103, g: 153, b: 160 }],
    ['#FFF', { r: 255, g: 255, b: 255 }],
    ['  #0a0a0a ', { r: 10, g: 10, b: 10 }],
    ['rgb(10, 20, 30)', { r: 10, g: 20, b: 30 }],
    ['rgb(10 20 30)', { r: 10, g: 20, b: 30 }],
    ['rgba(10, 20, 30, 0.5)', { r: 10, g: 20, b: 30 }],
    ['rgb(10 20 30 / 50%)', { r: 10, g: 20, b: 30 }],
    ['color(srgb 0.0941 0.0941 0.0941)', { r: 24, g: 24, b: 24 }],
    ['color(srgb 1 0.5 0 / 0.8)', { r: 255, g: 128, b: 0 }],
  ])('reads %s', (text, expected) => {
    expect(parseCssColor(text)).toEqual(expected);
  });

  it.each([
    [''],
    ['red'],
    ['oklch(0.2 0.1 200)'],
    ['color(display-p3 1 0 0)'],
    ['#12'],
    ['rgb(1, 2)'],
    ['var(--card)'],
    ['rgba(0, 0, 0, 0)'],
    ['rgb(10 20 30 / 0%)'],
    ['color(srgb 0.1 0.2 0.3 / 0)'],
  ])('leaves %j to the fallback instead of guessing', (text) => {
    expect(parseCssColor(text)).toBeNull();
  });

  it('keeps every channel inside the byte range', () => {
    expect(parseCssColor('rgb(300, 20, 30)')).toEqual({ r: 255, g: 20, b: 30 });
    expect(parseCssColor('color(srgb 1.4 0 0)')).toEqual({ r: 255, g: 0, b: 0 });
  });
});

describe('toHex', () => {
  it('pads every channel to two digits', () => {
    expect(toHex({ r: 0, g: 5, b: 255 })).toBe('#0005ff');
  });
});

describe('buildTerminalTheme', () => {
  const readFrom =
    (values: Record<string, Rgb>): ColorReader =>
    (variable) =>
      values[variable] ?? null;

  it('draws the surface, text and cursor in the colours of the app theme', () => {
    const theme = buildTerminalTheme(
      readFrom({
        '--card': { r: 24, g: 24, b: 24 },
        '--foreground': { r: 251, g: 251, b: 248 },
        '--primary': { r: 107, g: 163, b: 170 },
      }),
      true,
    );

    expect(theme.background).toBe('#181818');
    expect(theme.foreground).toBe('#fbfbf8');
    expect(theme.cursor).toBe('#6ba3aa');
    expect(theme.cursorAccent).toBe('#181818');
    expect(theme.selectionBackground).toBe('rgba(107, 163, 170, 0.32)');
    expect(theme.selectionInactiveBackground).toBe('rgba(107, 163, 170, 0.18)');
  });

  it('follows a custom theme rather than the defaults', () => {
    const theme = buildTerminalTheme(readFrom({ '--card': { r: 1, g: 2, b: 3 } }), false);

    expect(theme.background).toBe('#010203');
  });

  it('falls back, per theme, for a variable it cannot read', () => {
    const light = buildTerminalTheme(readFrom({}), false);
    const dark = buildTerminalTheme(readFrom({}), true);

    expect([light.background, light.foreground]).toEqual(['#ffffff', '#0a0a0a']);
    expect([dark.background, dark.foreground]).toEqual(['#181818', '#fbfbf8']);
  });

  it('uses the light palette on a light theme and the dark palette on a dark one', () => {
    expect(buildTerminalTheme(readFrom({}), false).red).toBe(ANSI_LIGHT.red);
    expect(buildTerminalTheme(readFrom({}), true).red).toBe(ANSI_DARK.red);
  });

  it('gives every one of the sixteen colours', () => {
    const names = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white'];
    for (const palette of [ANSI_LIGHT, ANSI_DARK]) {
      expect(Object.keys(palette).sort()).toEqual(
        [...names, ...names.map((name) => `bright${name[0].toUpperCase()}${name.slice(1)}`)].sort(),
      );
    }
  });
});

describe('the ANSI palettes stay legible on the surfaces they are drawn on', () => {
  const LIGHT_SURFACES = ['#ffffff', '#fdfdfb'].map(rgb);
  const DARK_SURFACES = ['#181818', '#0a0a0a'].map(rgb);
  const NORMAL = ['red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white'] as const;

  it.each([
    ['light', ANSI_LIGHT, LIGHT_SURFACES],
    ['dark', ANSI_DARK, DARK_SURFACES],
  ] as const)('reads at 4.5:1 for the colours programs print text in, on the %s theme', (_name, palette, surfaces) => {
    for (const surface of surfaces) {
      for (const name of NORMAL) {
        expect(contrast(rgb(palette[name]), surface), `${name} on ${toHex(surface)}`).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it.each([
    ['light', ANSI_LIGHT, LIGHT_SURFACES],
    ['dark', ANSI_DARK, DARK_SURFACES],
  ] as const)(
    'keeps every colour but black at 3:1 (dim text such as suggestions) on the %s theme',
    (_name, palette, surfaces) => {
      for (const surface of surfaces) {
        for (const [name, color] of Object.entries(palette)) {
          if (name !== 'black') {
            expect(contrast(rgb(color), surface), `${name} on ${toHex(surface)}`).toBeGreaterThanOrEqual(3);
          }
        }
      }
    },
  );
});

describe('readTerminalTheme', () => {
  const addStyle = (css: string) => {
    const style = document.createElement('style');
    style.textContent = css;
    document.head.appendChild(style);
  };
  const mountHost = (wrapper?: HTMLElement) => {
    const host = document.createElement('div');
    (wrapper ?? document.body).appendChild(host);
    if (wrapper) {
      document.body.appendChild(wrapper);
    }
    return host;
  };

  afterEach(() => {
    document.head.innerHTML = '';
    document.body.innerHTML = '';
  });

  it('reads the surface, text and accent from the theme variables around the terminal', () => {
    addStyle(':root { --card: #202122; --foreground: #fafafa; --primary: rgb(10, 20, 30); }');

    const theme = readTerminalTheme(mountHost());

    expect([theme.background, theme.foreground, theme.cursor]).toEqual(['#202122', '#fafafa', '#0a141e']);
  });

  it('reads a colour the theme mixes from others, as the browser reports it', () => {
    addStyle(':root { --card: color-mix(in srgb, #0a0a0a 94%, #fbfbf8 6%); }');

    expect(readTerminalTheme(mountHost()).background).toBe('#181818');
  });

  it('prefers what is set closest to the terminal, so a themed region keeps its own colours', () => {
    addStyle(':root { --card: #202122; }');
    const region = document.createElement('div');
    region.style.setProperty('--card', '#111111');

    expect(readTerminalTheme(mountHost(region)).background).toBe('#111111');
  });

  it('uses the default of the theme for a variable that is not set, not the text colour the probe would inherit', () => {
    addStyle('body { color: #ff0000; }');

    const theme = readTerminalTheme(mountHost());

    expect([theme.background, theme.foreground, theme.cursor]).toEqual(['#ffffff', '#0a0a0a', '#6799a0']);
  });

  it('takes the dark palette and defaults inside a dark theme', () => {
    const page = document.createElement('div');
    page.className = 'dark';

    const theme = readTerminalTheme(mountHost(page));

    expect([theme.background, theme.red]).toEqual(['#181818', ANSI_DARK.red]);
  });

  it('leaves nothing behind in the page', () => {
    const host = mountHost();

    readTerminalTheme(host);

    expect(host.childElementCount).toBe(0);
  });
});

describe('watchTerminalTheme', () => {
  const root = document.documentElement;
  // A mutation observer delivers after the current task's microtasks.
  const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
  const watch = () => {
    const style = document.createElement('style');
    style.textContent = ':root { --card: #ffffff; } .dark { --card: #101010; }';
    document.head.appendChild(style);
    const host = document.createElement('div');
    document.body.appendChild(host);
    const onChange = vi.fn();
    const stop = watchTerminalTheme(host, readTerminalTheme(host), onChange);
    return { onChange, stop };
  };

  afterEach(() => {
    root.className = '';
    root.removeAttribute('style');
    document.head.innerHTML = '';
    document.body.innerHTML = '';
  });

  it('reports the new theme when the page switches to another one', async () => {
    const { onChange, stop } = watch();

    root.classList.add('dark');
    await settle();

    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange.mock.calls[0][0].background).toBe('#101010');
    stop();
  });

  it('stays quiet when an attribute changes but the colours do not', async () => {
    const { onChange, stop } = watch();

    root.classList.add('unrelated');
    root.setAttribute('data-theme', 'unrelated');
    await settle();

    expect(onChange).not.toHaveBeenCalled();
    stop();
  });

  it('compares with what it last reported, so a repeat of the same colours is not reported again', async () => {
    const { onChange, stop } = watch();

    root.classList.add('dark');
    await settle();
    root.classList.add('unrelated');
    await settle();

    expect(onChange).toHaveBeenCalledTimes(1);
    stop();
  });

  it('reports a switch back as well', async () => {
    const { onChange, stop } = watch();

    root.classList.add('dark');
    await settle();
    root.classList.remove('dark');
    await settle();

    expect(onChange).toHaveBeenCalledTimes(2);
    expect(onChange.mock.calls[1][0].background).toBe('#ffffff');
    stop();
  });

  it('reports nothing once stopped', async () => {
    const { onChange, stop } = watch();

    stop();
    root.classList.add('dark');
    await settle();

    expect(onChange).not.toHaveBeenCalled();
  });
});
