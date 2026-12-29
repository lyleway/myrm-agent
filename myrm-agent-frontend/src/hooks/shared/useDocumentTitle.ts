import { useEffect } from 'react';

/** Keep the browser tab title in sync with the active page's translated heading. */
export function useDocumentTitle(title: string | null | undefined): void {
  useEffect(() => {
    if (title) {
      document.title = title;
    }
  }, [title]);
}
