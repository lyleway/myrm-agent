import { describe, expect, it } from 'vitest';
import {
  compilePreviewCode,
  extractPreviewModuleSpecifiers,
} from '../previewCompiler';
import { wrapCodeAsApp } from '@/lib/utils/reactCodeProcessor';

describe('compilePreviewCode', () => {
  it('compiles TSX with whitelisted React, lucide and Radix modules offline', () => {
    const source = `import React, { useState } from 'react';
import { Play } from 'lucide-react';
import * as Dialog from '@radix-ui/react-dialog';
export default function App() {
  const [count, setCount] = useState<number>(0);
  return <Dialog.Root><Play size={16} /><button onClick={() => setCount(count + 1)}>{count}</button></Dialog.Root>;
}`;
    const result = compilePreviewCode(wrapCodeAsApp(source, 'App.tsx'));
    expect(result.ok).toBe(true);
    if (!result.ok) {
      return;
    }
    expect(result.specifiers).toEqual(expect.arrayContaining(['react', 'lucide-react', '@radix-ui/react-dialog']));
    expect(result.code).toContain('require(\'react\')');
    expect(result.code).not.toContain('import React');
  });

  it('allows the unified radix-ui package namespace', () => {
    const source = `import { Dialog } from 'radix-ui';
export default function App() { return <Dialog.Root open={false} />; }`;
    const result = compilePreviewCode(wrapCodeAsApp(source, 'App.tsx'));
    expect(result.ok).toBe(true);
    if (!result.ok) {
      return;
    }
    expect(result.specifiers).toContain('radix-ui');
  });

  it('ignores require-like text in comments, strings, templates and regex literals', () => {
    const source = `import React from 'react';
// require('axios')
/* require("lodash") */
export default function App() {
  const text = "require('axios')";
  const template = \`require("lodash")\`;
  const pattern = /require\\("axios"\\)/;
  return <div>{text}{template}{String(pattern)}{String({}.require?.('axios'))}</div>;
}`;
    const result = compilePreviewCode(wrapCodeAsApp(source, 'App.tsx'));
    expect(result.ok).toBe(true);
    if (!result.ok) {
      return;
    }
    expect(result.specifiers).toEqual(['react']);
  });

  it('allows the local cn helper and CSS imports', () => {
    const source = `import React from 'react';
import { cn } from './lib/utils';
import './styles.css';
export default function App() { return <div className={cn('p-4', 'text-sm')}>ok</div>; }`;
    const result = compilePreviewCode(wrapCodeAsApp(source, 'App.tsx'));
    expect(result.ok).toBe(true);
    if (!result.ok) {
      return;
    }
    expect(result.specifiers).toEqual(expect.arrayContaining(['./lib/utils', './styles.css']));
  });

  it('fails closed for dependencies outside the offline whitelist', () => {
    const source = `import React from 'react';
import axios from 'axios';
export default function App() { return <div>{String(axios)}</div>; }`;
    const result = compilePreviewCode(wrapCodeAsApp(source, 'App.tsx'));
    expect(result.ok).toBe(false);
    if (result.ok) {
      return;
    }
    expect(result.kind).toBe('dependency');
    expect(result.dependency).toBe('axios');
  });

  it('converts dynamic imports to require and fails closed for unknown modules', () => {
    const source = `import React from 'react';
export default function App() { void import('lodash'); return <div />; }`;
    const result = compilePreviewCode(wrapCodeAsApp(source, 'App.tsx'));
    expect(result.ok).toBe(false);
    if (result.ok) {
      return;
    }
    expect(result.kind).toBe('dependency');
    expect(result.dependency).toBe('lodash');
  });

  it('reports syntax errors as compile failures', () => {
    const result = compilePreviewCode('export default function App( { return <div>;');
    expect(result.ok).toBe(false);
    if (result.ok) {
      return;
    }
    expect(result.kind).toBe('compile');
    expect(result.error.length).toBeGreaterThan(0);
  });
});

describe('extractPreviewModuleSpecifiers', () => {
  it('deduplicates require specifiers', () => {
    const specs = extractPreviewModuleSpecifiers(`require('react'); require("react"); require('./lib/utils');`);
    expect(specs).toEqual(['react', './lib/utils']);
  });

  it('skips comments, quoted strings, template literals, regex literals and member calls', () => {
    const specs = extractPreviewModuleSpecifiers(`
      // require('axios')
      /* require("lodash") */
      const a = "require('axios')";
      const b = 'require("lodash")';
      const c = \`require('axios')\`;
      const d = /require\\("axios"\\)/;
      const e = obj.require('axios');
      const f = obj . require('axios');
      require ( "react" );
    `);
    expect(specs).toEqual(['react']);
  });
});
