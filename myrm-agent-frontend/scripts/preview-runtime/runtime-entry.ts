/**
 * Offline runtime entry for React artifact previews.
 *
 * Built by scripts/build-preview-runtime.mjs into public/preview-runtime/react-preview-runtime.js as an IIFE.
 * The sandboxed iframe executes compiled user code with a fail-closed require() backed only by these modules.
 */

import * as ReactNS from 'react';
import * as ReactDOM from 'react-dom';
import * as ReactDOMClient from 'react-dom/client';
import * as Lucide from 'lucide-react';
import * as Radix from 'radix-ui';
import * as Zustand from 'zustand';
import clsx from 'clsx';
import { twMerge } from 'tailwind-merge';
import { cva } from 'class-variance-authority';
import previewConfig from '../../../shared/config/react-preview-modules.json';

type ModuleMap = Record<string, unknown>;
type ErrorReporter = (error: unknown) => void;

type ReactLike = typeof ReactNS;

const reactDefault = (ReactNS as unknown as { default?: ReactLike }).default ?? ReactNS;

function asModule(moduleValue: unknown, defaultValue?: unknown): Record<string, unknown> {
  const source =
    typeof moduleValue === 'object' && moduleValue !== null
      ? (moduleValue as Record<string, unknown>)
      : {};
  return {
    ...source,
    __esModule: true,
    default: defaultValue ?? source.default ?? source,
  };
}

const cn = (...inputs: Parameters<typeof clsx>): string => twMerge(clsx(inputs));

const cnModule = asModule({ clsx, twMerge, cn }, { clsx, twMerge, cn });

const radixNamespaces = previewConfig.radix as Record<string, string>;
const radixSource = Radix as unknown as Record<string, unknown>;
const radixModules: ModuleMap = Object.fromEntries(
  Object.entries(radixNamespaces).map(([pkg, namespace]) => [pkg, asModule(radixSource[namespace])]),
);

const builtinModules: ModuleMap = {
  react: asModule(ReactNS, reactDefault),
  'react-dom': asModule(ReactDOM),
  'react-dom/client': asModule(ReactDOMClient),
  'lucide-react': asModule(Lucide),
  'radix-ui': asModule(Radix),
  clsx: asModule({ default: clsx }, clsx),
  'tailwind-merge': asModule({ default: twMerge, twMerge }),
  'class-variance-authority': asModule({ default: cva, cva }),
  zustand: asModule(Zustand),
  './lib/utils': cnModule,
};
const aliasModules: ModuleMap = Object.fromEntries(
  Object.keys(previewConfig.aliases as Record<string, string>).map((alias) => [alias, cnModule]),
);
const modules: ModuleMap = {
  ...builtinModules,
  ...aliasModules,
  ...radixModules,
};

let reportError: ErrorReporter = () => undefined;

function formatError(error: unknown): string {
  if (error instanceof Error) {
    return error.stack || error.message;
  }
  return String(error);
}

function installErrorReporting(): void {
  reportError = (error: unknown): void => {
    try {
      window.parent.postMessage(
        { type: 'myrm-preview-error', message: formatError(error) },
        '*',
      );
    } catch {
      // parent may already be closed
    }
  };
  window.addEventListener('error', (event) => {
    reportError(event.error ?? event.message);
  });
  window.addEventListener('unhandledrejection', (event) => {
    reportError(event.reason);
  });
}

interface ErrorBoundaryState {
  error: Error | null;
}

class PreviewErrorBoundary extends ReactNS.Component<
  { children?: ReactNS.ReactNode },
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error): void {
    reportError(error);
  }

  render() {
    if (this.state.error) {
      return null;
    }
    return this.props.children;
  }
}

function mount(component: ReactNS.ComponentType): void {
  const container = document.getElementById('root');
  if (!container) {
    throw new Error('Preview root element is missing');
  }
  const root = ReactDOMClient.createRoot(container);
  root.render(
    ReactNS.createElement(
      PreviewErrorBoundary,
      null,
      ReactNS.createElement(component),
    ),
  );
}

function previewRequire(id: string): unknown {
  if (id.startsWith('.') && id.endsWith('.css')) {
    return {};
  }
  if (!Object.prototype.hasOwnProperty.call(modules, id)) {
    const error = new Error(`Unsupported dependency: ${id}`);
    (error as Error & { code?: string }).code = 'UNSUPPORTED_DEPENDENCY';
    throw error;
  }
  return modules[id];
}

installErrorReporting();

const runtime = {
  modules,
  require: previewRequire,
  mount,
  reportError: (error: unknown): void => reportError(error),
  React: ReactNS,
};

(globalThis as typeof globalThis & { myrmPreviewRuntime?: typeof runtime }).myrmPreviewRuntime =
  runtime;
export default runtime;
