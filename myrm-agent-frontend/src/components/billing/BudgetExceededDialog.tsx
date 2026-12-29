'use client';

import { useState } from 'react';
import Link from '@/lib/router-link';
import { useTranslations } from 'use-intl';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/primitives/alert-dialog';
import { Button } from '@/components/primitives/button';
import { useBudgetExceededStore } from '@/store/useBudgetExceededStore';
import { isSandbox } from '@/lib/deploy-mode';
import useAuthStore from '@/store/useAuthStore';
import { useSubscription } from '@/hooks/billing/useSubscription';
import { toast } from '@/lib/utils/toast';

export default function BudgetExceededDialog() {
  const t = useTranslations('billing.exceeded');
  const pricingT = useTranslations('billing.pricing');
  const { open, requiredWu, availableWu, close } = useBudgetExceededStore();
  const { token } = useAuthStore();
  const { isPaidPlan } = useSubscription();
  const [topupLoading, setTopupLoading] = useState(false);

  if (!isSandbox()) {
    return null;
  }

  const handleTopup = async () => {
    setTopupLoading(true);
    try {
      const authToken = token || localStorage.getItem('auth_token');
      const origin = window.location.origin;
      const response = await fetch('/api/billing/topup', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(authToken ? { Authorization: `Bearer ${authToken}` } : {}),
        },
        body: JSON.stringify({
          amount_usd: 5,
          success_url: `${origin}/payment/success?type=topup&session_id={CHECKOUT_SESSION_ID}`,
          cancel_url: `${origin}/payment/cancel`,
        }),
      });
      if (!response.ok) {
        toast.error(pricingT('checkoutFailed'));
        return;
      }
      const data = (await response.json()) as { checkout_url?: string };
      if (data.checkout_url) {
        window.location.href = data.checkout_url;
      }
    } catch {
      toast.error(pricingT('checkoutFailed'));
    } finally {
      setTopupLoading(false);
    }
  };

  return (
    <AlertDialog open={open} onOpenChange={(next) => (!next ? close() : undefined)}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{t('title')}</AlertDialogTitle>
          <AlertDialogDescription>
            {t('description', {
              required: requiredWu ?? 0,
              available: availableWu ?? 0,
            })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{t('dismiss')}</AlertDialogCancel>
          {isPaidPlan && (
            <Button variant="outline" disabled={topupLoading} onClick={handleTopup}>
              {topupLoading ? pricingT('processing') : t('topup')}
            </Button>
          )}
          <AlertDialogAction asChild>
            <Link href="/pricing" onClick={close}>
              {t('upgrade')}
            </Link>
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
