package com.myrmagent.mobile.ui.chat

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.SmallFloatingActionButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.session.StreamStatus
import com.myrmagent.mobile.ui.ComposerSubmissionGuard
import com.myrmagent.mobile.ui.HtmlPreviewDocument
import com.myrmagent.mobile.ui.MyrmViewModel
import com.myrmagent.mobile.ui.ReadOnlyWebViewPreview
import com.myrmagent.mobile.ui.TakeoverPreviewCard
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.loadOlderHistory
import com.myrmagent.mobile.ui.refreshTakeoverSnapshot
import com.myrmagent.mobile.ui.selectSpawnAgent
import com.myrmagent.mobile.ui.selectSpawnProject
import com.myrmagent.mobile.ui.setChatInput
import com.myrmagent.mobile.ui.startNewChat
import com.myrmagent.mobile.ui.stopChat
import com.myrmagent.mobile.ui.submitComposer
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChatCanvas(
    viewModel: MyrmViewModel,
    onOpenDrawer: () -> Unit,
) {
    val chat by viewModel.chat.collectAsStateWithLifecycle()
    val hub by viewModel.hub.collectAsStateWithLifecycle()
    val spawn by viewModel.spawn.collectAsStateWithLifecycle()
    val selectedChatId by viewModel.selectedChatId.collectAsStateWithLifecycle()
    val selectedAgentId by viewModel.selectedSpawnAgentId.collectAsStateWithLifecycle()
    val selectedProjectId by viewModel.selectedSpawnProjectId.collectAsStateWithLifecycle()
    val chatInput by viewModel.chatInput.collectAsStateWithLifecycle()
    val isSpawning by viewModel.isSpawning.collectAsStateWithLifecycle()
    val notice by viewModel.notice.collectAsStateWithLifecycle()

    val palette = MyrmThemeTokens.colors
    val listState = rememberLazyListState()
    val scope = rememberCoroutineScope()
    var showTakeover by remember { mutableStateOf(false) }
    var htmlPreviewDoc by remember { mutableStateOf<String?>(null) }
    val previewTitle = str("chat.preview_title")
    val jumpBottomLabel = str("chat.jump_bottom")

    val effectiveChatId = selectedChatId.ifBlank { chat.chatId.orEmpty() }
    val activeTitle =
        remember(effectiveChatId, hub.sessions) {
            val active = hub.sessions?.activeSessions?.firstOrNull { it.chatId == effectiveChatId }
            val recent = hub.sessions?.recentSessions?.firstOrNull { it.chatId == effectiveChatId }
            recent?.title?.takeIf { it.isNotBlank() }
                ?: active?.agentName?.takeIf { it.isNotBlank() }
                ?: ""
        }
    // Reserved slot for WORKBENCH R4 persisted executor badge.
    val executorBadge =
        remember(effectiveChatId, chat.agentId, spawn.options.agents) {
            spawn.options.agents.firstOrNull { it.id == (chat.agentId ?: selectedAgentId) }?.name.orEmpty()
        }

    val isNearBottom by remember {
        derivedStateOf {
            val info = listState.layoutInfo
            val lastVisible = info.visibleItemsInfo.lastOrNull()?.index ?: 0
            info.totalItemsCount == 0 || lastVisible >= info.totalItemsCount - 2
        }
    }

    val headerCount =
        (if (chat.hasMoreHistory && effectiveChatId.isNotBlank()) 1 else 0) +
            (if (chat.toolProgress.isNotEmpty()) 1 else 0)
    val streamingHintCount = if (chat.streaming && chat.lines.none { it.streaming }) 1 else 0
    val lastItemIndex = headerCount + chat.lines.size + streamingHintCount - 1

    val lastLine = chat.lines.lastOrNull()
    val scrollKey = remember(lastLine?.id, lastLine?.text?.length) {
        ComposerSubmissionGuard.scrollTriggerKey(lastLine?.id?.toString(), lastLine?.text?.length ?: 0)
    }
    LaunchedEffect(scrollKey, lastItemIndex) {
        if (scrollKey.isNotEmpty() && lastItemIndex >= 0 && isNearBottom) {
            listState.scrollToItem(lastItemIndex)
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(palette.background)
            .statusBarsPadding(),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 8.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            IconButton(onClick = onOpenDrawer) {
                Icon(MyrmIcons.Menu, contentDescription = null, tint = palette.foreground, modifier = Modifier.size(21.dp))
            }
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = activeTitle.ifBlank { str("chat.new_title") },
                    color = palette.foreground,
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                if (executorBadge.isNotBlank()) {
                    Text(
                        text = executorBadge,
                        color = palette.primary,
                        fontSize = 11.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            if (effectiveChatId.isNotBlank()) {
                IconButton(
                    onClick = {
                        viewModel.refreshTakeoverSnapshot(effectiveChatId)
                        showTakeover = true
                    },
                ) {
                    Icon(MyrmIcons.Eye, contentDescription = str("chat.takeover_title"), tint = palette.mutedForeground, modifier = Modifier.size(20.dp))
                }
            }
            IconButton(onClick = { viewModel.startNewChat() }) {
                Icon(MyrmIcons.Plus, contentDescription = str("drawer.new_chat"), tint = palette.foreground, modifier = Modifier.size(20.dp))
            }
        }
        HorizontalDivider(color = palette.border, thickness = 0.75.dp)

        if (chat.status == StreamStatus.RECONNECTING || chat.status == StreamStatus.STOPPED || chat.error != null) {
            val statusKey =
                when {
                    chat.error != null -> "chat.error_banner"
                    chat.status == StreamStatus.RECONNECTING -> "chat.reconnecting"
                    else -> "chat.stopped"
                }
            val bannerColor = if (chat.error != null) palette.destructiveText else palette.warning
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(bannerColor.copy(alpha = 0.10f))
                    .padding(horizontal = 16.dp, vertical = 6.dp),
            ) {
                Text(str(statusKey), color = bannerColor, fontSize = 12.sp)
            }
        }

        Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
            if (chat.lines.isEmpty() && effectiveChatId.isBlank()) {
                EmptyChatCanvas(
                    agents = spawn.options.agents.map { it.id to it.name },
                    projects = spawn.options.projects.map { it.id to it.name },
                    selectedAgentId = selectedAgentId,
                    selectedProjectId = selectedProjectId,
                    onSelectAgent = { viewModel.selectSpawnAgent(it) },
                    onSelectProject = { viewModel.selectSpawnProject(it) },
                )
            } else {
                LazyColumn(
                    state = listState,
                    modifier = Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(horizontal = 18.dp, vertical = 16.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp),
                ) {
                    if (chat.hasMoreHistory && effectiveChatId.isNotBlank()) {
                        item(key = "load-older") {
                            Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                                TextButton(
                                    onClick = { viewModel.loadOlderHistory(effectiveChatId) },
                                    enabled = !chat.loadingOlder,
                                ) {
                                    Text(
                                        text = if (chat.loadingOlder) str("common.loading") else str("chat.load_older"),
                                        color = palette.primary,
                                        fontSize = 13.sp,
                                    )
                                }
                            }
                        }
                    }
                    if (chat.toolProgress.isNotEmpty()) {
                        item(key = "tool-progress") {
                            ToolProgressPill(chat.toolProgress.map { "${it.label} · ${it.status}" })
                        }
                    }
                    items(chat.lines, key = { it.id }) { line ->
                        MessageRow(
                            line = line,
                            onPreviewHtml = { source ->
                                htmlPreviewDoc = HtmlPreviewDocument.make(previewTitle, source)
                            },
                        )
                    }
                    if (chat.streaming && chat.lines.none { it.streaming }) {
                        item(key = "streaming-hint") {
                            Text(str("chat.streaming"), color = palette.mutedForeground, fontSize = 13.sp)
                        }
                    }
                }
            }

            JumpToBottomButton(
                visible = chat.lines.isNotEmpty() && !isNearBottom,
                label = jumpBottomLabel,
                onClick = {
                    scope.launch {
                        if (lastItemIndex >= 0) listState.animateScrollToItem(lastItemIndex)
                    }
                },
                modifier = Modifier
                    .align(Alignment.BottomEnd)
                    .padding(end = 16.dp, bottom = 12.dp),
            )
        }

        Column(
            modifier = Modifier
                .fillMaxWidth()
                .navigationBarsPadding()
                .imePadding(),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            InlineApprovalSheet(viewModel = viewModel)
            if (notice != null) {
                Row(
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 18.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = notice?.let { it.detail ?: str(it.key) }.orEmpty(),
                        color = if (notice?.isError == true) palette.destructiveText else palette.primary,
                        fontSize = 12.sp,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = { viewModel.clearNotice() }) {
                        Text(str("common.close"), color = palette.mutedForeground, fontSize = 12.sp)
                    }
                }
            }
            ComposerBar(
                text = chatInput,
                isStreaming = chat.streaming || chat.turnRunning,
                isBusy = isSpawning,
                onTextChange = { viewModel.setChatInput(it) },
                onSend = { viewModel.submitComposer() },
                onStop = { viewModel.stopChat() },
            )
        }
    }

    if (showTakeover && effectiveChatId.isNotBlank()) {
        ModalBottomSheet(onDismissRequest = { showTakeover = false }, containerColor = palette.background) {
            Box(modifier = Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
                TakeoverPreviewCard(viewModel = viewModel, chatId = effectiveChatId)
            }
            Spacer(Modifier.height(16.dp))
        }
    }

    if (htmlPreviewDoc != null) {
        ModalBottomSheet(onDismissRequest = { htmlPreviewDoc = null }, containerColor = palette.background) {
            Column(
                modifier = Modifier.fillMaxWidth().height(420.dp).padding(horizontal = 16.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(str("chat.preview_title"), color = palette.foreground, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                Box(modifier = Modifier.weight(1f).fillMaxWidth().clip(RoundedCornerShape(MyrmRadii.Md))) {
                    ReadOnlyWebViewPreview(html = htmlPreviewDoc.orEmpty())
                }
            }
        }
    }
}

@Composable
private fun JumpToBottomButton(
    visible: Boolean,
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val palette = MyrmThemeTokens.colors
    AnimatedVisibility(visible = visible, modifier = modifier) {
        SmallFloatingActionButton(
            onClick = onClick,
            shape = CircleShape,
            containerColor = palette.card,
            contentColor = palette.foreground,
        ) {
            Icon(MyrmIcons.ArrowDown, contentDescription = label, modifier = Modifier.size(18.dp))
        }
    }
}
