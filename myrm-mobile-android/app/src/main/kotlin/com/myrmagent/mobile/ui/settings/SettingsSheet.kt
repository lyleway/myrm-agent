package com.myrmagent.mobile.ui.settings

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.BuildConfig
import com.myrmagent.mobile.ui.MyrmViewModel
import com.myrmagent.mobile.ui.i18n.AppLanguage
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.theme.AppearanceMode
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsSheet(
    viewModel: MyrmViewModel,
    onDismiss: () -> Unit,
    onOpenScanner: () -> Unit,
    onOpenDiagnostics: () -> Unit,
) {
    val hosts by viewModel.hosts.collectAsStateWithLifecycle()
    val activeHostId by viewModel.activeHostId.collectAsStateWithLifecycle()
    val themeMode by viewModel.themeMode.collectAsStateWithLifecycle()
    val language by viewModel.language.collectAsStateWithLifecycle()
    var confirmDisconnect by remember { mutableStateOf(false) }
    val palette = MyrmThemeTokens.colors

    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = palette.background) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .navigationBarsPadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(18.dp),
        ) {
            Text(
                text = str("settings.title"),
                color = palette.foreground,
                fontSize = 20.sp,
                fontWeight = FontWeight.SemiBold,
            )

            Button(
                onClick = {
                    onDismiss()
                    onOpenScanner()
                },
                colors = ButtonDefaults.buttonColors(
                    containerColor = palette.accentWarm,
                    contentColor = palette.accentWarmForeground,
                ),
                shape = RoundedCornerShape(MyrmRadii.Md),
                modifier = Modifier.fillMaxWidth().height(48.dp),
            ) {
                Icon(MyrmIcons.QrCode, contentDescription = null, modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(8.dp))
                Text(str("settings.scan_add"), fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
            }

            // Connected computers
            SectionCard(title = str("settings.devices")) {
                hosts.forEachIndexed { idx, host ->
                    val isActive = host.id == activeHostId
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { viewModel.switchHost(host.id) }
                            .padding(vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Box(
                            modifier = Modifier
                                .size(8.dp)
                                .background(if (host.paired) palette.primary else palette.border, CircleShape),
                        )
                        Column(modifier = Modifier.weight(1f)) {
                            Text(host.label, color = palette.foreground, fontSize = 14.sp, fontWeight = if (isActive) FontWeight.SemiBold else FontWeight.Normal)
                            Text(
                                text = if (host.paired) str("settings.device_connected") else str("settings.device_disconnected"),
                                color = palette.mutedForeground,
                                fontSize = 12.sp,
                            )
                        }
                        if (isActive) {
                            Icon(MyrmIcons.Check, contentDescription = null, tint = palette.primary, modifier = Modifier.size(16.dp))
                        }
                    }
                    if (idx < hosts.lastIndex) HorizontalDivider(color = palette.border)
                }
                TextButton(onClick = viewModel::addHost) {
                    Text(str("settings.add_slot"), color = palette.primary, fontSize = 13.sp)
                }
            }

            // Appearance selector
            SectionCard(title = str("settings.appearance")) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SegmentOption(
                        label = str("settings.theme_system"),
                        selected = themeMode == AppearanceMode.SYSTEM,
                        onClick = { viewModel.setThemeMode(AppearanceMode.SYSTEM) },
                        modifier = Modifier.weight(1f),
                    )
                    SegmentOption(
                        label = str("settings.theme_light"),
                        selected = themeMode == AppearanceMode.LIGHT,
                        onClick = { viewModel.setThemeMode(AppearanceMode.LIGHT) },
                        modifier = Modifier.weight(1f),
                    )
                    SegmentOption(
                        label = str("settings.theme_dark"),
                        selected = themeMode == AppearanceMode.DARK,
                        onClick = { viewModel.setThemeMode(AppearanceMode.DARK) },
                        modifier = Modifier.weight(1f),
                    )
                }
            }

            // Language selector
            SectionCard(title = str("settings.language")) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SegmentOption(
                        label = str("settings.lang_system"),
                        selected = language == AppLanguage.SYSTEM,
                        onClick = { viewModel.setLanguage(AppLanguage.SYSTEM) },
                        modifier = Modifier.weight(1f),
                    )
                    SegmentOption(
                        label = str("settings.lang_zh"),
                        selected = language == AppLanguage.ZH,
                        onClick = { viewModel.setLanguage(AppLanguage.ZH) },
                        modifier = Modifier.weight(1f),
                    )
                    SegmentOption(
                        label = str("settings.lang_en"),
                        selected = language == AppLanguage.EN,
                        onClick = { viewModel.setLanguage(AppLanguage.EN) },
                        modifier = Modifier.weight(1f),
                    )
                }
            }

            // Secondary diagnostics entry
            SectionCard(title = null) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable(onClick = onOpenDiagnostics)
                        .padding(vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        Text(str("settings.diagnostics"), color = palette.foreground, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                        Text(str("settings.diagnostics_subtitle"), color = palette.mutedForeground, fontSize = 12.sp)
                    }
                    Icon(MyrmIcons.ChevronRight, contentDescription = null, tint = palette.mutedForeground, modifier = Modifier.size(16.dp))
                }
            }

            // About & privacy
            SectionCard(title = str("settings.about")) {
                Text(
                    text = "${str("settings.version")} ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})",
                    color = palette.foreground,
                    fontSize = 13.sp,
                )
                Text(str("settings.control_plane_note"), color = palette.mutedForeground, fontSize = 12.sp, lineHeight = 18.sp)
                Text(str("settings.privacy_note"), color = palette.mutedForeground, fontSize = 12.sp, lineHeight = 18.sp)
            }

            TextButton(
                onClick = { confirmDisconnect = true },
                modifier = Modifier.align(Alignment.CenterHorizontally),
            ) {
                Text(str("settings.disconnect"), color = palette.destructiveText, fontSize = 13.sp)
            }
            Spacer(Modifier.height(12.dp))
        }
    }

    if (confirmDisconnect) {
        AlertDialog(
            onDismissRequest = { confirmDisconnect = false },
            containerColor = palette.card,
            title = { Text(str("settings.disconnect_confirm_title"), color = palette.foreground) },
            text = { Text(str("settings.disconnect_confirm_body"), color = palette.mutedForeground) },
            dismissButton = {
                TextButton(onClick = { confirmDisconnect = false }) {
                    Text(str("common.cancel"), color = palette.mutedForeground)
                }
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        confirmDisconnect = false
                        onDismiss()
                        viewModel.revokeActiveHost()
                    },
                ) {
                    Text(str("settings.disconnect"), color = palette.destructiveText)
                }
            },
        )
    }
}

@Composable
private fun SectionCard(title: String?, content: @Composable () -> Unit) {
    val palette = MyrmThemeTokens.colors
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (!title.isNullOrBlank()) {
            Text(title, color = palette.mutedForeground, fontSize = 12.sp, fontWeight = FontWeight.Medium)
        }
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(MyrmRadii.Lg))
                .background(palette.card)
                .border(1.dp, palette.border, RoundedCornerShape(MyrmRadii.Lg))
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            content()
        }
    }
}

@Composable
private fun SegmentOption(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val palette = MyrmThemeTokens.colors
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(MyrmRadii.Sm))
            .background(if (selected) palette.primary else palette.secondary)
            .clickable(onClick = onClick)
            .padding(vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = label,
            color = if (selected) palette.primaryForeground else palette.foreground,
            fontSize = 12.sp,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
        )
    }
}
