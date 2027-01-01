import { ThemeProvider as AppThemeProvider, useTheme } from '@/lib/theme';
import { useEffect, type ReactNode } from 'react';

const ThemeColorMeta = () => {
  const { resolvedTheme } = useTheme();

  useEffect(() => {
    const metaThemeColor = document.querySelector('meta[name="theme-color"]');
    if (metaThemeColor) {
      const color = resolvedTheme === 'dark' ? '#0a0a0a' : '#fdfdfb';
      metaThemeColor.setAttribute('content', color);
    }
  }, [resolvedTheme]);

  return null;
};

const ThemeProviderComponent = ({ children }: { children: ReactNode }) => {
  return (
    <AppThemeProvider defaultTheme="dark" enableSystem>
      <ThemeColorMeta />
      {children}
    </AppThemeProvider>
  );
};

export default ThemeProviderComponent;
