/**
 * [INPUT]
 * - React.lazy / Suspense (POS: client-only code splitting)
 *
 * [OUTPUT]
 * - default dynamic(loader, options): drop-in replacement for next/dynamic's default export
 *
 * [POS]
 * Wraps React.lazy with Suspense and accepts next/dynamic's loading/ssr options so lazy artifact previews keep their
 * loading placeholders without relying on Next's module loader.
 */

import { Suspense, lazy, type ComponentType } from 'react';

interface DynamicOptions {
  ssr?: boolean;
  loading?: ComponentType<Record<string, unknown>>;
}

export default function dynamic<TProps extends object>(
  loader: () => Promise<ComponentType<TProps>>,
  options?: DynamicOptions,
): ComponentType<TProps>;
export default function dynamic<TProps extends object>(
  loader: () => Promise<{ default: ComponentType<TProps> }>,
  options?: DynamicOptions,
): ComponentType<TProps>;
export default function dynamic<TProps extends object>(
  loader: () => Promise<ComponentType<TProps> | { default: ComponentType<TProps> }>,
  options?: DynamicOptions,
): ComponentType<TProps> {
  const LazyComponent = lazy(async () => {
    const loaded = await loader();
    if (typeof loaded === 'object' && loaded !== null && 'default' in loaded) {
      return loaded;
    }
    return { default: loaded as ComponentType<TProps> };
  });
  const Loading = options?.loading;

  return function DynamicComponent(props: TProps) {
    return (
      <Suspense fallback={Loading ? <Loading {...(props as Record<string, unknown>)} /> : null}>
        <LazyComponent {...props} />
      </Suspense>
    );
  };
}
