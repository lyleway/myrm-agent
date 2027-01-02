package com.myrmagent.mobile.ui.settings

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.BuildConfig
import com.myrmagent.mobile.core.KeyFingerprint
import com.myrmagent.mobile.ui.MyrmViewModel
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens

// Secondary diagnostics page (allowlisted by ToC purity CI gate for troubleshooting details).
@Composable
fun DiagnosticsScreen(
    viewModel: MyrmViewModel,
    onBack: () -> Unit,
) {
    val hosts by viewModel.hosts.collectAsStateWithLifecycle()
    val activeHostId by viewModel.activeHostId.collectAsStateWithLifecycle()
    val activeHost = hosts.firstOrNull { it.id == activeHostId } ?: hosts.firstOrNull()
    val sessionState by viewModel.sessionState.collectAsStateWithLifecycle()
    val pairingInfo by viewModel.pairingInfo.collectAsStateWithLifecycle()
    val pairingInput by viewModel.pairingInput.collectAsStateWithLifecycle()
    val palette = MyrmThemeTokens.colors
    val fingerprint = KeyFingerprint.ofPublicKeyB64(sessionState?.serverPublicKeyB64)

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(palette.background)
            .statusBarsPadding()
            .navigationBarsPadding(),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onBack) {
                Icon(MyrmIcons.Back, contentDescription = str("common.back"), tint = palette.foreground)
            }
            Text(
                text = str("settings.diagnostics"),
                color = palette.foreground,
                fontSize = 18.sp,
                fontWeight = FontWeight.SemiBold,
            )
        }
        HorizontalDivider(color = palette.border)

        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            DiagCard(title = "Connection status") {
                DiagRow("Host", activeHost?.label ?: "-")
                DiagRow("Channel", activeHost?.channelValue()?.name ?: "-")
                DiagRow("Origin", activeHost?.baseUrl ?: "-")
                if (!activeHost?.relayDeviceId.isNullOrBlank()) {
                    DiagRow("Relay device", activeHost?.relayDeviceId.orEmpty())
                }
                DiagRow("Session established", if (sessionState?.established == true) "Yes" else "No")
                DiagRow("Session generation", sessionState?.generation?.toString() ?: "-")
                DiagRow("Session prefix", sessionState?.sessionIdPrefix ?: "-")
                DiagRow("Safety code (SHA-512)", fingerprint ?: "-", mono = true)
                DiagRow("Storage", "Android Keystore (AES-GCM)")
                DiagRow("Build", "${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE}) / ${BuildConfig.BUILD_TYPE}")
            }

            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedButton(onClick = viewModel::refreshToken, modifier = Modifier.weight(1f)) {
                    Text("Refresh connection", color = palette.foreground, fontSize = 13.sp)
                }
                OutlinedButton(onClick = viewModel::revokeActiveHost, modifier = Modifier.weight(1f)) {
                    Text(str("settings.disconnect"), color = palette.destructiveText, fontSize = 13.sp)
                }
            }

            DiagCard(title = "Manual pairing link inspection") {
                OutlinedTextField(
                    value = pairingInput,
                    onValueChange = viewModel::setPairingInput,
                    placeholder = { Text("https://…/mobile#e2ee=…&pair=…", fontSize = 12.sp) },
                    maxLines = 3,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedButton(
                        onClick = { viewModel.inspectPairingLink(pairingInput) },
                        enabled = pairingInput.isNotBlank(),
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("Inspect", color = palette.foreground, fontSize = 13.sp)
                    }
                    Button(
                        onClick = { viewModel.applyPairingLink(pairingInput) },
                        enabled = pairingInput.isNotBlank(),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = palette.accentWarm,
                            contentColor = palette.accentWarmForeground,
                        ),
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("Pair", fontSize = 13.sp)
                    }
                }
                if (pairingInfo != null) {
                    HorizontalDivider(color = palette.border)
                    DiagRow("Sanitized URL", pairingInfo?.sanitizedUrl ?: "-", mono = true)
                    DiagRow("Channel", pairingInfo?.channel?.name ?: "-")
                    DiagRow("Target path", pairingInfo?.targetPath ?: "-")
                    val previewFp = KeyFingerprint.ofPublicKeyB64(pairingInfo?.desktopPublicKeyB64)
                    DiagRow("Fingerprint", previewFp ?: "-", mono = true)
                }
            }
        }
    }
}

@Composable
private fun DiagCard(title: String, content: @Composable () -> Unit) {
    val palette = MyrmThemeTokens.colors
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(palette.card, RoundedCornerShape(MyrmRadii.Lg))
            .border(1.dp, palette.border, RoundedCornerShape(MyrmRadii.Lg))
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(title, color = palette.mutedForeground, fontSize = 12.sp, fontWeight = FontWeight.Medium)
        content()
    }
}

@Composable
private fun DiagRow(label: String, value: String, mono: Boolean = false) {
    val palette = MyrmThemeTokens.colors
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(label, color = palette.mutedForeground, fontSize = 11.sp)
        Text(
            text = value,
            color = palette.foreground,
            fontSize = 13.sp,
            fontFamily = if (mono) FontFamily.Monospace else FontFamily.Default,
        )
    }
}
