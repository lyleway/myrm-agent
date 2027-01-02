package com.myrmagent.mobile.ui.shell

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.ui.ComposerSubmissionGuard
import com.myrmagent.mobile.ui.MyrmViewModel
import com.myrmagent.mobile.ui.PairingQrScanner
import com.myrmagent.mobile.ui.chat.ChatCanvas
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.openChat
import com.myrmagent.mobile.ui.refreshCron
import com.myrmagent.mobile.ui.settings.DiagnosticsScreen
import com.myrmagent.mobile.ui.settings.SchedulesSheet
import com.myrmagent.mobile.ui.settings.SettingsSheet
import com.myrmagent.mobile.ui.startNewChat
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens
import kotlinx.coroutines.launch

private enum class ActiveOverlay {
    NONE,
    SETTINGS,
    DIAGNOSTICS,
    SCHEDULES,
    SCANNER,
}

@Composable
fun MyrmShell(viewModel: MyrmViewModel) {
    val hosts by viewModel.hosts.collectAsStateWithLifecycle()
    val activeHostId by viewModel.activeHostId.collectAsStateWithLifecycle()
    val activeHost = hosts.firstOrNull { it.id == activeHostId } ?: hosts.firstOrNull()
    val pairingInput by viewModel.pairingInput.collectAsStateWithLifecycle()
    val pendingIntentPreview by viewModel.pendingIntentPreview.collectAsStateWithLifecycle()
    val notice by viewModel.notice.collectAsStateWithLifecycle()
    val sessionState by viewModel.sessionState.collectAsStateWithLifecycle()
    val hub by viewModel.hub.collectAsStateWithLifecycle()
    val approvals by viewModel.approvals.collectAsStateWithLifecycle()
    val externalApprovals by viewModel.externalApprovals.collectAsStateWithLifecycle()
    val selectedChatId by viewModel.selectedChatId.collectAsStateWithLifecycle()

    var overlay by remember { mutableStateOf(ActiveOverlay.NONE) }
    val drawerState = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    val palette = MyrmThemeTokens.colors

    val noticeText = notice?.let { item -> item.detail ?: str(item.key) }

    if (overlay == ActiveOverlay.SCANNER) {
        ScannerOverlay(
            onScanned = { link ->
                overlay = ActiveOverlay.NONE
                viewModel.pairScannedLink(link)
            },
            onClose = { overlay = ActiveOverlay.NONE },
            onFallback = {
                overlay = ActiveOverlay.NONE
                viewModel.reportScanFallback("onboarding.camera_unavailable")
            },
        )
        return
    }

    if (!ComposerSubmissionGuard.isPairedActiveHost(activeHost?.paired)) {
        OnboardingScreen(
            pairingInput = pairingInput,
            noticeText = noticeText,
            noticeIsError = notice?.isError == true,
            onPairingInputChange = viewModel::setPairingInput,
            onApplyPairingLink = viewModel::applyPairingLink,
            onOpenScanner = { overlay = ActiveOverlay.SCANNER },
            onCameraUnavailable = viewModel::reportScanFallback,
        )
        pendingIntentPreview?.let { preview ->
            IntentPairingConfirmDialog(
                preview = preview,
                onConfirm = viewModel::confirmPendingIntentPairing,
                onCancel = viewModel::cancelPendingIntentPairing,
            )
        }
        return
    }

    if (overlay == ActiveOverlay.DIAGNOSTICS) {
        DiagnosticsScreen(
            viewModel = viewModel,
            onBack = { overlay = ActiveOverlay.SETTINGS },
        )
        return
    }

    ModalNavigationDrawer(
        drawerState = drawerState,
        drawerContent = {
            SidebarDrawer(
                activeHost = activeHost,
                isOnline = sessionState?.established == true,
                pendingMobileApprovals = approvals.sumOf { it.batch.items.size } + externalApprovals.approvals.size,
                desktopOnlyApprovals = externalApprovals.desktopOnly,
                activeSessions = hub.sessions?.activeSessions.orEmpty(),
                recentSessions = hub.sessions?.recentSessions.orEmpty(),
                selectedChatId = selectedChatId,
                onOpenChat = { chatId ->
                    scope.launch { drawerState.close() }
                    viewModel.openChat(chatId)
                },
                onOpenPending = {
                    scope.launch { drawerState.close() }
                },
                onOpenDeviceSettings = {
                    scope.launch { drawerState.close() }
                    overlay = ActiveOverlay.SETTINGS
                },
                onOpenSchedules = {
                    scope.launch { drawerState.close() }
                    overlay = ActiveOverlay.SCHEDULES
                    viewModel.refreshCron()
                },
                onOpenSettings = {
                    scope.launch { drawerState.close() }
                    overlay = ActiveOverlay.SETTINGS
                },
                onNewChat = {
                    scope.launch { drawerState.close() }
                    viewModel.startNewChat()
                },
            )
        },
    ) {
        Box(modifier = Modifier.fillMaxSize().background(palette.background)) {
            ChatCanvas(
                viewModel = viewModel,
                onOpenDrawer = {
                    viewModel.refreshHub()
                    scope.launch { drawerState.open() }
                },
            )
            when (overlay) {
                ActiveOverlay.SETTINGS -> {
                    SettingsSheet(
                        viewModel = viewModel,
                        onDismiss = { overlay = ActiveOverlay.NONE },
                        onOpenScanner = { overlay = ActiveOverlay.SCANNER },
                        onOpenDiagnostics = { overlay = ActiveOverlay.DIAGNOSTICS },
                    )
                }
                ActiveOverlay.SCHEDULES -> {
                    SchedulesSheet(
                        viewModel = viewModel,
                        onDismiss = { overlay = ActiveOverlay.NONE },
                    )
                }
                else -> Unit
            }
            pendingIntentPreview?.let { preview ->
                IntentPairingConfirmDialog(
                    preview = preview,
                    onConfirm = viewModel::confirmPendingIntentPairing,
                    onCancel = viewModel::cancelPendingIntentPairing,
                )
            }
        }
    }
}

@Composable
private fun IntentPairingConfirmDialog(
    preview: uniffi.myrm_mobile_core.PairingLinkInfo,
    onConfirm: () -> Unit,
    onCancel: () -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    val fingerprint = com.myrmagent.mobile.core.KeyFingerprint.ofPublicKeyB64(preview.desktopPublicKeyB64) ?: "-"
    val channelKey =
        when (preview.channel) {
            uniffi.myrm_mobile_core.MobileChannel.LAN -> "pairing.channel_lan"
            uniffi.myrm_mobile_core.MobileChannel.TAILSCALE -> "pairing.channel_tailscale"
            uniffi.myrm_mobile_core.MobileChannel.SELF_HOSTED_RELAY -> "pairing.channel_self_hosted_relay"
            uniffi.myrm_mobile_core.MobileChannel.PUBLIC_TUNNEL -> "pairing.channel_public_tunnel"
        }
    AlertDialog(
        onDismissRequest = onCancel,
        containerColor = palette.card,
        title = { Text(str("pairing.confirm_title"), color = palette.foreground) },
        text = {
            Column {
                Text("${str("pairing.origin_label")}: ${preview.origin}", color = palette.foreground, fontSize = 13.sp)
                Text("${str("pairing.channel_label")}: ${str(channelKey)}", color = palette.mutedForeground, fontSize = 12.sp)
                Text("${str("pairing.safety_code_label")}: $fingerprint", color = palette.mutedForeground, fontSize = 12.sp)
            }
        },
        dismissButton = {
            TextButton(onClick = onCancel) { Text(str("common.cancel"), color = palette.mutedForeground) }
        },
        confirmButton = {
            TextButton(onClick = onConfirm) { Text(str("common.confirm"), color = palette.accentWarm) }
        },
    )
}

@Composable
private fun ScannerOverlay(
    onScanned: (String) -> Unit,
    onClose: () -> Unit,
    onFallback: (String) -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    Column(modifier = Modifier.fillMaxSize().background(palette.background).statusBarsPadding()) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onClose) {
                Icon(MyrmIcons.Close, contentDescription = str("common.close"), tint = palette.foreground)
            }
            Text(
                text = str("qr.title"),
                color = palette.foreground,
                fontSize = 17.sp,
                fontWeight = FontWeight.SemiBold,
            )
        }
        Text(
            text = str("qr.hint"),
            color = palette.mutedForeground,
            fontSize = 13.sp,
            modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
        )
        Box(modifier = Modifier.fillMaxWidth().weight(1f).padding(16.dp)) {
            PairingQrScanner(
                onDecoded = onScanned,
                onUnavailable = onFallback,
            )
        }
    }
}
