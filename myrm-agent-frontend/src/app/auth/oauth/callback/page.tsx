'use client';

import { useEffect, useState } from 'react';
import Link from '@/lib/router-link';
import { useRouter, useSearchParams } from '@/lib/router';
import { useTranslations } from 'use-intl';
import { Loader2, Shield } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/primitives/card';
import { sanitizeAuthRedirectPath } from '@/lib/auth-redirect';
import { buildDesktopDeepLink, parseDesktopReturn } from '@/lib/desktop-oauth';
import { resolveCpBaseUrl } from '@/lib/cp-base-url';
import useAuthStore from '@/store/useAuthStore';
import { syncCookieLocaleToPersonalSettings } from '@/lib/locale-personal-sync';

export default function OAuthCallbackPage() {
  const t = useTranslations('auth.oauth');
  const router = useRouter();
  const searchParams = useSearchParams();
  const cpLogin = useAuthStore((s) => s.login);

  const [error, setError] = useState('');
  const [desktopLink, setDesktopLink] = useState<string | null>(null);

  useEffect(() => {
    const oauthError = searchParams.get('error');
    if (oauthError) {
      setError(oauthError);
      return;
    }

    const exchange = searchParams.get('exchange');
    const postAuthPath = sanitizeAuthRedirectPath(searchParams.get('redirect')) ?? '/';

    if (!exchange) {
      setError(t('missingToken'));
      return;
    }

    // 桌面回跳：一次性 exchange 经用户显式点击 myrmagent:// 深链交回桌面，由桌面自己兑换，不在此浏览器落会话。
    const desktopReturn = parseDesktopReturn(searchParams.get('redirect'));
    if (desktopReturn) {
      setDesktopLink(buildDesktopDeepLink(exchange, desktopReturn.state));
      return;
    }

    void (async () => {
      try {
        const response = await fetch(`${resolveCpBaseUrl()}/api/auth/oauth/exchange`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ exchange }),
        });
        const data = await response.json();
        if (!response.ok) {
          setError(typeof data.detail === 'string' ? data.detail : t('failed'));
          return;
        }
        await cpLogin(data.token, { id: data.user_id, email: data.email });
        await syncCookieLocaleToPersonalSettings();
        window.location.href = postAuthPath;
      } catch {
        setError(t('failed'));
      }
    })();
  }, [cpLogin, router, searchParams, t]);

  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-primary-50 via-background to-primary-50 dark:from-gray-900 dark:via-background dark:to-gray-900 p-4">
      <Card className="w-full max-w-md shadow-2xl border-border/60 backdrop-blur-sm">
        <CardHeader className="space-y-2 text-center">
          <div className="mx-auto w-12 h-12 bg-primary-100 dark:bg-primary-900/30 rounded-full flex items-center justify-center mb-2">
            <Shield className="w-6 h-6 text-primary-600 dark:text-primary-400" />
          </div>
          <CardTitle className="text-2xl font-bold">{t('title')}</CardTitle>
          <CardDescription>{error ? t('failed') : t('description')}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col items-center gap-4 py-6">
          {error ? (
            <>
              <p className="text-sm text-destructive-text text-center px-2">{error}</p>
              <Button asChild variant="outline" className="w-full sm:w-auto">
                <Link href="/auth/login">{t('backToLogin')}</Link>
              </Button>
            </>
          ) : desktopLink ? (
            <>
              <p className="text-sm text-muted-foreground text-center px-2">{t('desktopDescription')}</p>
              <Button
                type="button"
                className="w-full sm:w-auto"
                onClick={() => {
                  window.location.href = desktopLink;
                }}
              >
                {t('openInDesktop')}
              </Button>
            </>
          ) : (
            <Loader2 className="w-8 h-8 animate-spin text-primary-600 dark:text-primary-400" />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
