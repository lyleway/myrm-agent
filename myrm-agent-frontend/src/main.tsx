import { createRoot } from 'react-dom/client';
import { RouterProvider } from 'react-router-dom';
import './app/globals.css';
import './app/fonts.css';
import { createAppRouter } from '@/app/router';
import E2eBridgeLoader from '@/components/dev/E2eBridgeLoader';
import { loadClientShellMessages, resolveInitialLocale } from '@/i18n/client-messages';

async function bootstrap(): Promise<void> {
  const locale = resolveInitialLocale();
  const shellMessages = await loadClientShellMessages(locale);
  const root = document.getElementById('root');
  if (!root) {
    throw new Error('Root element #root is missing from index.html');
  }
  createRoot(root).render(
    <>
      {process.env.NODE_ENV !== 'production' && <E2eBridgeLoader />}
      <RouterProvider router={createAppRouter(locale, shellMessages)} />
    </>,
  );
}

void bootstrap();
