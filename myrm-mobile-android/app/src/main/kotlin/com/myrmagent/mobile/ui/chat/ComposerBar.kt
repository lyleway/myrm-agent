package com.myrmagent.mobile.ui.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens

@Composable
fun ComposerBar(
    text: String,
    isStreaming: Boolean,
    isBusy: Boolean,
    onTextChange: (String) -> Unit,
    onSend: () -> Unit,
    onStop: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val palette = MyrmThemeTokens.colors
    val shape = RoundedCornerShape(MyrmRadii.Xl)
    val canSend = text.isNotBlank() && !isBusy

    Row(
        modifier = modifier
            .fillMaxWidth()
            .padding(horizontal = 14.dp, vertical = 10.dp)
            .clip(shape)
            .background(palette.card)
            .border(1.dp, palette.border, shape)
            .padding(start = 16.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.Bottom,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Box(
            modifier = Modifier
                .weight(1f)
                .heightIn(min = 36.dp, max = 128.dp)
                .padding(vertical = 7.dp),
            contentAlignment = Alignment.CenterStart,
        ) {
            if (text.isEmpty()) {
                Text(
                    text = str("chat.composer_placeholder"),
                    color = palette.mutedForeground,
                    fontSize = 15.sp,
                )
            }
            BasicTextField(
                value = text,
                onValueChange = onTextChange,
                textStyle = TextStyle(color = palette.foreground, fontSize = 15.sp, lineHeight = 22.sp),
                cursorBrush = SolidColor(palette.primary),
                modifier = Modifier.fillMaxWidth(),
            )
        }

        // Keep Send visible while streaming whenever the user types a mid-turn /steer message.
        if (isStreaming) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                if (canSend) {
                    IconButton(
                        onClick = onSend,
                        modifier = Modifier
                            .size(36.dp)
                            .clip(CircleShape)
                            .background(palette.primary),
                    ) {
                        Icon(
                            imageVector = MyrmIcons.Send,
                            contentDescription = str("chat.send"),
                            tint = palette.primaryForeground,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                }
                IconButton(
                    onClick = onStop,
                    modifier = Modifier
                        .size(36.dp)
                        .clip(CircleShape)
                        .background(palette.secondary),
                ) {
                    Icon(
                        imageVector = MyrmIcons.Stop,
                        contentDescription = str("chat.stop"),
                        tint = palette.foreground,
                        modifier = Modifier.size(16.dp),
                    )
                }
            }
        } else {
            IconButton(
                onClick = onSend,
                enabled = canSend,
                modifier = Modifier
                    .size(36.dp)
                    .clip(CircleShape)
                    .background(if (canSend) palette.primary else palette.secondary),
            ) {
                Icon(
                    imageVector = MyrmIcons.Send,
                    contentDescription = str("chat.send"),
                    tint = if (canSend) palette.primaryForeground else palette.mutedForeground,
                    modifier = Modifier.size(18.dp),
                )
            }
        }
    }
}
