package com.myrmagent.mobile.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val MyrmColors =
    darkColorScheme(
        primary = Color(0xFF6CB6FF),
        onPrimary = Color(0xFF00213A),
        primaryContainer = Color(0xFF1B4A6B),
        onPrimaryContainer = Color(0xFFD3E8FF),
        secondary = Color(0xFFB6C8DC),
        background = Color(0xFF101418),
        onBackground = Color(0xFFE1E6EB),
        surface = Color(0xFF161B21),
        onSurface = Color(0xFFE1E6EB),
        surfaceVariant = Color(0xFF222932),
        onSurfaceVariant = Color(0xFFC2CAD3),
        error = Color(0xFFFFB4AB),
        onError = Color(0xFF690005),
    )

@Composable
fun MyrmTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = MyrmColors, content = content)
}
