package com.myrmagent.mobile.ui.settings

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.ui.MyrmViewModel
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.refreshCron
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens
import com.myrmagent.mobile.ui.triggerCron

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SchedulesSheet(
    viewModel: MyrmViewModel,
    onDismiss: () -> Unit,
) {
    val state by viewModel.tasks.collectAsStateWithLifecycle()
    val palette = MyrmThemeTokens.colors

    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = palette.background) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .navigationBarsPadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = str("schedules.title"),
                    color = palette.foreground,
                    fontSize = 20.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                OutlinedButton(onClick = { viewModel.refreshCron() }, enabled = !state.loading) {
                    Text(str("common.refresh"), color = palette.foreground, fontSize = 13.sp)
                }
            }

            if (state.actionMessageKey != null) {
                Text(str(state.actionMessageKey ?: "common.done"), color = palette.primary, fontSize = 13.sp)
            }

            when {
                state.loading && state.jobs.isEmpty() -> {
                    Text(str("common.loading"), color = palette.mutedForeground, fontSize = 14.sp)
                }
                state.restricted -> {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(MyrmRadii.Lg))
                            .background(palette.card)
                            .border(1.dp, palette.border, RoundedCornerShape(MyrmRadii.Lg))
                            .padding(16.dp),
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        Icon(MyrmIcons.Laptop, contentDescription = null, tint = palette.primary, modifier = Modifier.size(20.dp))
                        Text(
                            text = str("schedules.remote_restricted"),
                            color = palette.foreground,
                            fontSize = 14.sp,
                            lineHeight = 20.sp,
                        )
                    }
                }
                state.errorKey != null -> {
                    Text(str(state.errorKey ?: "schedules.error_load"), color = palette.destructiveText, fontSize = 13.sp)
                }
                state.jobs.isEmpty() -> {
                    Text(str("schedules.empty"), color = palette.mutedForeground, fontSize = 14.sp)
                }
                else -> {
                    for (job in state.jobs) {
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(MyrmRadii.Lg))
                                .background(palette.card)
                                .border(1.dp, palette.border, RoundedCornerShape(MyrmRadii.Lg))
                                .padding(14.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Text(job.name, color = palette.foreground, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                            Text(job.schedule, color = palette.mutedForeground, fontSize = 12.sp)
                            if (!job.nextRunAt.isNullOrBlank()) {
                                Text("${str("schedules.next_run")}: ${job.nextRunAt}", color = palette.mutedForeground, fontSize = 12.sp)
                            }
                            if (!job.lastStatus.isNullOrBlank()) {
                                Text("${str("schedules.last_run")}: ${job.lastStatus}", color = palette.mutedForeground, fontSize = 12.sp)
                            }
                            OutlinedButton(onClick = { viewModel.triggerCron(job.id) }) {
                                Text(str("schedules.run_now"), color = palette.primary, fontSize = 12.sp)
                            }
                        }
                    }
                }
            }
            Spacer(Modifier.height(16.dp))
        }
    }
}
