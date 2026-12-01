'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { toast } from '@/hooks/shared/useToast';
import { useXaiDeviceLogin } from '@/hooks/shared/useXaiDeviceLogin';
import {
  disconnectGoogleWorkspaceOAuth,
  fetchGoogleWorkspaceOAuthConfig,
  fetchGoogleWorkspaceOAuthStatus,
  openGoogleAuthorizationUrl,
  pollGoogleWorkspaceOAuthState,
  startGoogleWorkspaceOAuth,
} from '@/services/google-workspace-oauth';
import { disconnectProviderOAuth } from '@/services/provider-oauth';
import { disconnectProviderSubscription } from '@/store/config/providerSubscription';
import { apiRequest } from '@/lib/api';
import {
  OAUTH_POLL_INTERVAL_MS,
  OAUTH_POLL_TIMEOUT_MS,
  type OauthCredentialRecord,
  type OauthIntegration,
} from './credentialsConstants';

const XAI_DISPLAY_NAME = 'xAI / SuperGrok';

export function useCredentialsOAuth() {
  const t = useTranslations('settings.credentials');

  const [oauthCreds, setOauthCreds] = useState<OauthCredentialRecord[]>([]);
  const [isOauthLoading, setIsOauthLoading] = useState(false);
  const [connectModalTarget, setConnectModalTarget] = useState<OauthIntegration | null>(null);
  const [disconnectConfirmTarget, setDisconnectConfirmTarget] = useState<OauthIntegration | null>(null);

  const [tokenInput, setTokenInput] = useState('');
  const [userIdInput, setUserIdInput] = useState('');
  const [scopeInput, setScopeInput] = useState('');
  const [googleOauthPolling, setGoogleOauthPolling] = useState(false);
  const [googleOauthConfigured, setGoogleOauthConfigured] = useState<boolean | null>(null);
  const [googleWorkspaceWriteEnabled, setGoogleWorkspaceWriteEnabled] = useState(false);
  const googlePollRef = useRef<NodeJS.Timeout | null>(null);

  useEffect(() => {
    return () => {
      if (googlePollRef.current) {
        clearInterval(googlePollRef.current);
      }
    };
  }, []);

  const fetchOauthCreds = useCallback(async () => {
    try {
      setIsOauthLoading(true);
      const data = await apiRequest<OauthCredentialRecord[]>('/integrations/oauth', { silent: true });
      setOauthCreds(data || []);
      try {
        const gwStatus = await fetchGoogleWorkspaceOAuthStatus();
        setGoogleWorkspaceWriteEnabled(Boolean(gwStatus.connected && gwStatus.write_enabled));
      } catch {
        setGoogleWorkspaceWriteEnabled(false);
      }
    } catch (error) {
      console.error('Failed to load OAuth integrations:', error);
    } finally {
      setIsOauthLoading(false);
    }
  }, []);

  const {
    phase: xaiLoginPhase,
    userCode: xaiLoginUserCode,
    verificationUrl: xaiLoginVerificationUrl,
    start: startXaiLogin,
    cancel: cancelXaiLogin,
  } = useXaiDeviceLogin({
    onConnected: () => {
      setConnectModalTarget(null);
      toast({ title: t('connectSuccess', { name: XAI_DISPLAY_NAME }) });
      fetchOauthCreds();
    },
    onFailed: (reason) => {
      toast({
        title: reason === 'timeout' ? t('xaiOauthTimeout') : t('connectError', { name: XAI_DISPLAY_NAME }),
        variant: 'destructive',
      });
    },
  });

  const handleConnectOauth = useCallback(async () => {
    if (!connectModalTarget) {
      return;
    }
    if (!tokenInput.trim()) {
      toast({ title: t('tokenRequired'), variant: 'destructive' });
      return;
    }

    try {
      await apiRequest(`/integrations/oauth/${connectModalTarget.id}`, {
        method: 'POST',
        body: JSON.stringify({
          token: tokenInput.trim(),
          user_id: userIdInput.trim() || null,
          scope: scopeInput.trim() || null,
        }),
      });
      toast({ title: t('connectSuccess', { name: connectModalTarget.name }) });
      setConnectModalTarget(null);
      setTokenInput('');
      setUserIdInput('');
      setScopeInput('');
      fetchOauthCreds();
    } catch (error) {
      console.error('Failed to connect:', error);
      toast({ title: t('connectError', { name: connectModalTarget.name }), variant: 'destructive' });
    }
  }, [connectModalTarget, fetchOauthCreds, scopeInput, t, tokenInput, userIdInput]);

  const handleDisconnectOauth = useCallback(async () => {
    if (!disconnectConfirmTarget) {
      return;
    }

    try {
      if (disconnectConfirmTarget.oauthFlow === 'google_workspace') {
        await disconnectGoogleWorkspaceOAuth();
      } else if (disconnectConfirmTarget.oauthFlow === 'xai_device_code') {
        await disconnectProviderOAuth('xai');
        disconnectProviderSubscription('xai');
      } else {
        await apiRequest(`/integrations/oauth/${disconnectConfirmTarget.id}`, {
          method: 'DELETE',
        });
      }
      toast({ title: t('disconnectSuccess', { name: disconnectConfirmTarget.name }) });
      setDisconnectConfirmTarget(null);
      fetchOauthCreds();
    } catch (error) {
      console.error('Failed to disconnect:', error);
      toast({ title: t('disconnectError', { name: disconnectConfirmTarget.name }), variant: 'destructive' });
    }
  }, [disconnectConfirmTarget, fetchOauthCreds, t]);

  const handleGoogleWorkspaceConnect = useCallback(
    async (tier: 'readonly' | 'write' = 'readonly') => {
      setGoogleOauthPolling(true);
      try {
        const config = await fetchGoogleWorkspaceOAuthConfig();
        setGoogleOauthConfigured(config.configured);
        if (!config.configured) {
          toast({ title: t('googleOauthNotConfigured'), variant: 'destructive' });
          setGoogleOauthPolling(false);
          return;
        }

        const startRes = await startGoogleWorkspaceOAuth(tier);
        await openGoogleAuthorizationUrl(startRes.authorization_url);

        if (googlePollRef.current) {
          clearInterval(googlePollRef.current);
        }
        const pollStartedAt = Date.now();
        googlePollRef.current = setInterval(async () => {
          if (Date.now() - pollStartedAt > OAUTH_POLL_TIMEOUT_MS) {
            if (googlePollRef.current) {
              clearInterval(googlePollRef.current);
            }
            setGoogleOauthPolling(false);
            toast({ title: t('googleOauthTimeout'), variant: 'destructive' });
            return;
          }
          try {
            const statusRes = await pollGoogleWorkspaceOAuthState(startRes.state);
            if (statusRes.status === 'success') {
              if (googlePollRef.current) {
                clearInterval(googlePollRef.current);
              }
              setGoogleOauthPolling(false);
              setConnectModalTarget(null);
              if (statusRes.skill_was_user_disabled) {
                toast({ title: t('googleOauthConnectedSkillDisabled') });
              } else if (statusRes.skill_auto_enabled) {
                toast({
                  title:
                    tier === 'write'
                      ? t('googleOauthWriteConnectedSkillEnabled')
                      : t('googleOauthConnectedSkillEnabled'),
                });
              } else {
                toast({
                  title:
                    tier === 'write'
                      ? t('googleOauthWriteConnected')
                      : t('connectSuccess', { name: 'Google Workspace' }),
                });
              }
              fetchOauthCreds();
            } else if (statusRes.status === 'expired_or_invalid') {
              if (googlePollRef.current) {
                clearInterval(googlePollRef.current);
              }
              setGoogleOauthPolling(false);
              toast({ title: t('connectError', { name: 'Google Workspace' }), variant: 'destructive' });
            }
          } catch {
            // ignore polling errors
          }
        }, OAUTH_POLL_INTERVAL_MS);
      } catch (error) {
        setGoogleOauthPolling(false);
        toast({
          title: t('connectError', { name: 'Google Workspace' }),
          description: String(error),
          variant: 'destructive',
        });
      }
    },
    [fetchOauthCreds, t],
  );

  const handleXaiOAuthConnect = useCallback(async () => {
    const verificationUrl = await startXaiLogin();
    if (verificationUrl) {
      window.open(verificationUrl, '_blank', 'noopener,noreferrer');
    }
  }, [startXaiLogin]);

  const openConnectModal = useCallback(async (plat: OauthIntegration) => {
    setConnectModalTarget(plat);
    setTokenInput('');
    setUserIdInput('');
    setScopeInput('');
    if (plat.oauthFlow === 'google_workspace') {
      try {
        const config = await fetchGoogleWorkspaceOAuthConfig();
        setGoogleOauthConfigured(config.configured);
      } catch {
        setGoogleOauthConfigured(false);
      }
    } else {
      setGoogleOauthConfigured(null);
    }
  }, []);

  const closeConnectModal = useCallback(() => {
    if (googlePollRef.current) {
      clearInterval(googlePollRef.current);
    }
    cancelXaiLogin();
    setGoogleOauthPolling(false);
    setConnectModalTarget(null);
    setTokenInput('');
    setUserIdInput('');
    setScopeInput('');
  }, [cancelXaiLogin]);

  return {
    closeConnectModal,
    connectModalTarget,
    disconnectConfirmTarget,
    fetchOauthCreds,
    googleOauthConfigured,
    googleOauthPolling,
    googleWorkspaceWriteEnabled,
    handleConnectOauth,
    handleDisconnectOauth,
    handleGoogleWorkspaceConnect,
    handleXaiOAuthConnect,
    isOauthLoading,
    oauthCreds,
    openConnectModal,
    scopeInput,
    setDisconnectConfirmTarget,
    setScopeInput,
    setTokenInput,
    setUserIdInput,
    tokenInput,
    userIdInput,
    xaiOauthPolling: xaiLoginPhase !== 'idle',
    xaiUserCode: xaiLoginUserCode ?? '',
    xaiVerificationUrl: xaiLoginVerificationUrl ?? '',
  };
}
