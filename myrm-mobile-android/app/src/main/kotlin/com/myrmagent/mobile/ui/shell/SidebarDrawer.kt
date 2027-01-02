package com.myrmagent.mobile.ui.shell

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.myrmagent.mobile.data.HostRecord
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens
import uniffi.myrm_mobile_core.ActiveSessionDto
import uniffi.myrm_mobile_core.RecentSessionDto

@Composable
fun SidebarDrawer(
    activeHost: HostRecord?,
    isOnline: Boolean,
    pendingMobileApprovals: Int,
    desktopOnlyApprovals: Int,
    activeSessions: List<ActiveSessionDto>,
    recentSessions: List<RecentSessionDto>,
    selectedChatId: String,
    onOpenChat: (String) -> Unit,
    onOpenPending: () -> Unit,
    onOpenDeviceSettings: () -> Unit,
    onOpenSchedules: () -> Unit,
    onOpenSettings: () -> Unit,
    onNewChat: () -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    val totalNeedsYou = pendingMobileApprovals + desktopOnlyApprovals
    val activeIds = activeSessions.map { it.chatId }.toSet()
    val filteredRecent = recentSessions.filterNot { it.chatId in activeIds }
    val newChatLabel = str("drawer.new_chat")
    val runningLabel = str("drawer.status_running")

    ModalDrawerSheet(
        drawerContainerColor = palette.background,
        drawerContentColor = palette.foreground,
        modifier = Modifier.fillMaxWidth(0.84f),
    ) {
        Column(
            modifier = Modifier
                .fillMaxHeight()
                .statusBarsPadding()
                .navigationBarsPadding()
                .padding(horizontal = 16.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            // 1. Device pill
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(MyrmRadii.Lg))
                    .background(palette.card)
                    .border(1.dp, palette.border, RoundedCornerShape(MyrmRadii.Lg))
                    .clickable(onClick = onOpenDeviceSettings)
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Box(
                    modifier = Modifier
                        .size(9.dp)
                        .background(if (isOnline) palette.primary else palette.warning, CircleShape),
                )
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = activeHost?.label?.ifBlank { str("app.name") } ?: str("app.name"),
                        color = palette.foreground,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        text = if (isOnline) str("common.online") else str("common.offline"),
                        color = palette.mutedForeground,
                        fontSize = 12.sp,
                    )
                }
                Icon(
                    imageVector = MyrmIcons.ChevronRight,
                    contentDescription = str("drawer.switch_device"),
                    tint = palette.mutedForeground,
                    modifier = Modifier.size(16.dp),
                )
            }

            // 2. Dynamic "Needs You" block (hidden when 0)
            if (totalNeedsYou > 0) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(MyrmRadii.Md))
                        .background(palette.card)
                        .border(1.dp, palette.accentWarm.copy(alpha = 0.45f), RoundedCornerShape(MyrmRadii.Md))
                        .clickable(onClick = onOpenPending)
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(
                                MyrmIcons.Shield,
                                contentDescription = null,
                                tint = palette.accentWarm,
                                modifier = Modifier.size(15.dp),
                            )
                            Text(
                                str("drawer.needs_you"),
                                color = palette.foreground,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                        Box(
                            modifier = Modifier
                                .clip(CircleShape)
                                .background(palette.accentWarm)
                                .padding(horizontal = 7.dp, vertical = 2.dp),
                        ) {
                            Text(
                                text = totalNeedsYou.toString(),
                                color = palette.accentWarmForeground,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                    if (desktopOnlyApprovals > 0) {
                        // Reserved slot for KANBAN R4 read-only desktop-only approval hints.
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Icon(
                                MyrmIcons.Laptop,
                                contentDescription = null,
                                tint = palette.mutedForeground,
                                modifier = Modifier.size(13.dp),
                            )
                            Text(
                                text = "${str("drawer.desktop_only_hint")} ($desktopOnlyApprovals)",
                                color = palette.mutedForeground,
                                fontSize = 12.sp,
                            )
                        }
                    }
                }
            }

            // 3. Minimal session list
            LazyColumn(
                modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                if (activeSessions.isNotEmpty()) {
                    item(key = "header-active") {
                        SectionTitle(str("drawer.active_chats"))
                    }
                    items(activeSessions, key = { "active-${it.chatId}" }) { session ->
                        SessionRow(
                            title = session.agentName?.takeIf { it.isNotBlank() }
                                ?: session.agentType?.takeIf { it.isNotBlank() }
                                ?: newChatLabel,
                            subtitle = runningLabel,
                            selected = session.chatId == selectedChatId,
                            running = true,
                            onClick = { onOpenChat(session.chatId) },
                        )
                    }
                }
                if (filteredRecent.isNotEmpty()) {
                    item(key = "header-recent") {
                        Spacer(Modifier.height(8.dp))
                        SectionTitle(str("drawer.recent_chats"))
                    }
                    items(filteredRecent, key = { "recent-${it.chatId}" }) { session ->
                        // Idle chats show a single concise title line only.
                        SessionRow(
                            title = session.title?.takeIf { it.isNotBlank() }
                                ?: session.agentName?.takeIf { it.isNotBlank() }
                                ?: newChatLabel,
                            subtitle = null,
                            selected = session.chatId == selectedChatId,
                            running = false,
                            onClick = { onOpenChat(session.chatId) },
                        )
                    }
                }
                if (activeSessions.isEmpty() && filteredRecent.isEmpty()) {
                    item(key = "empty-chats") {
                        Text(
                            text = str("drawer.no_chats"),
                            color = palette.mutedForeground,
                            fontSize = 13.sp,
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 20.dp),
                        )
                    }
                }
            }

            HorizontalDivider(color = palette.border)

            // 4. Footer utility entries
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                FooterAction(icon = MyrmIcons.Plus, label = str("drawer.new_chat"), onClick = onNewChat)
                FooterAction(icon = MyrmIcons.Clock, label = str("drawer.schedules"), onClick = onOpenSchedules)
                FooterAction(icon = MyrmIcons.Settings, label = str("drawer.settings"), onClick = onOpenSettings)
            }
        }
    }
}

@Composable
private fun SectionTitle(label: String) {
    val palette = MyrmThemeTokens.colors
    Text(
        text = label,
        color = palette.mutedForeground,
        fontSize = 12.sp,
        fontWeight = FontWeight.Medium,
        modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
    )
}

@Composable
private fun SessionRow(
    title: String,
    subtitle: String?,
    selected: Boolean,
    running: Boolean,
    onClick: () -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    val shape = RoundedCornerShape(MyrmRadii.Md)
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(if (selected) palette.secondary else palette.background)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = if (subtitle != null) 9.dp else 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (running) {
            Box(
                modifier = Modifier
                    .size(7.dp)
                    .background(palette.primary, CircleShape),
            )
        }
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = title,
                color = palette.foreground,
                fontSize = 14.sp,
                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            if (subtitle != null) {
                Text(
                    text = subtitle,
                    color = palette.primary,
                    fontSize = 12.sp,
                    maxLines = 1,
                )
            }
        }
    }
}

@Composable
private fun FooterAction(icon: ImageVector, label: String, onClick: () -> Unit) {
    val palette = MyrmThemeTokens.colors
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(MyrmRadii.Md))
            .clickable(onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(icon, contentDescription = null, tint = palette.mutedForeground, modifier = Modifier.size(18.dp))
        Text(label, color = palette.foreground, fontSize = 14.sp)
    }
}
