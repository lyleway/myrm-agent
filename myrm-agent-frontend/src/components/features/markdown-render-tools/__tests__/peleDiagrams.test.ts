/**
 * Pele 黄金冒烟用例：覆盖 Mermaid 常用图类、主题 CSS 变量、输出可净化为安全 SVG。
 */
import { describe, expect, it } from 'vitest';
import { render } from 'pele';
import { buildPeleThemeStyle, sanitizeMermaidSvg } from '../mermaid-theme';

const SAMPLES: Record<string, string> = {
  flowchart: 'flowchart LR\n A[Hello] --> B[World]',
  sequence: 'sequenceDiagram\n Alice->>Bob: Hi\n Bob-->>Alice: Hello',
  classDiagram: 'classDiagram\n class Animal\n Animal : +name',
  state: 'stateDiagram-v2\n [*] --> Idle\n Idle --> Busy',
  er: 'erDiagram\n CUSTOMER ||--o{ ORDER : places',
  gantt: 'gantt\n title Plan\n section Build\n Task: 2024-01-01, 2d',
  pie: 'pie title Share\n "A": 3\n "B": 2',
  journey: 'journey\n title Trip\n section Start\n Walk: 5: Me',
  gitGraph: 'gitGraph\n commit\n branch dev\n commit',
  timeline: 'timeline\n title History\n 2024 : Launch',
  quadrant: 'quadrantChart\n title Matrix\n x-axis Low --> High\n y-axis Low --> High\n Item: [0.3, 0.7]',
  xychart: 'xychart-beta\n title Usage\n x-axis [A,B]\n y-axis 0 --> 5\n bar [1,3]',
};

describe('Pele diagram compatibility', () => {
  it.each(Object.entries(SAMPLES))('renders %s and sanitizes to a safe svg', (_type, source) => {
    const result = render(source, { links: false, images: false });
    expect(result.svg).toContain('<svg');
    expect(result.width).toBeGreaterThan(0);
    expect(result.height).toBeGreaterThan(0);

    const sanitized = sanitizeMermaidSvg(result.svg);
    expect(sanitized.startsWith('<svg')).toBe(true);
    expect(sanitized.toLowerCase()).not.toContain('<script');
    expect(sanitized.toLowerCase()).not.toContain('foreignobject');
    expect(sanitized).not.toMatch(/\son[a-z]+\s*=/i);
  });

  it('maps theme CSS variables for light and dark mode', () => {
    const light = buildPeleThemeStyle(false);
    const dark = buildPeleThemeStyle(true);
    expect(light['--pele-bg']).not.toEqual(dark['--pele-bg']);
    expect(light['--pele-fg']).toBeTruthy();
    expect(light['--pele-font']).toBeTruthy();
  });
});
