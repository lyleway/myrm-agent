package com.myrmagent.mobile.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier

private data class Tab(val id: String, val label: String, val glyph: String)

private val TABS =
    listOf(
        Tab("hub", "Hub", "H"),
        Tab("chat", "Chat", "C"),
        Tab("approvals", "Approvals", "A"),
        Tab("tasks", "Tasks", "T"),
        Tab("settings", "Settings", "S"),
    )

@Composable
fun MyrmApp(viewModel: MyrmViewModel) {
    var selectedTab by remember { mutableStateOf("hub") }
    Scaffold(
        bottomBar = {
            NavigationBar {
                for (tab in TABS) {
                    NavigationBarItem(
                        selected = selectedTab == tab.id,
                        onClick = { selectedTab = tab.id },
                        icon = { Text(tab.glyph) },
                        label = { Text(tab.label) },
                    )
                }
            }
        },
    ) { innerPadding ->
        Box(modifier = Modifier.padding(innerPadding)) {
            when (selectedTab) {
                "hub" -> HubScreen(viewModel, onOpenChat = { selectedTab = "chat" })
                "chat" -> ChatScreen(viewModel, onOpenApprovals = { selectedTab = "approvals" })
                "approvals" -> ApprovalsScreen(viewModel)
                "tasks" -> TasksScreen(viewModel)
                else -> SettingsScreen(viewModel)
            }
        }
    }
}
