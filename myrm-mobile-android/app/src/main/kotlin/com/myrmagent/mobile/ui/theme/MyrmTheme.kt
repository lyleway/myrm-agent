package com.myrmagent.mobile.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

enum class AppearanceMode(val storageValue: String) {
    SYSTEM("system"),
    LIGHT("light"),
    DARK("dark"),
    ;

    companion object {
        fun fromStorage(raw: String?): AppearanceMode =
            entries.firstOrNull { it.storageValue == raw } ?: SYSTEM
    }
}

@Immutable
data class MyrmPalette(
    val isDark: Boolean,
    val background: Color,
    val foreground: Color,
    val card: Color,
    val popover: Color,
    val secondary: Color,
    val muted: Color,
    val mutedForeground: Color,
    val border: Color,
    val input: Color,
    val primary: Color,
    val primaryForeground: Color,
    val primaryHover: Color,
    val primaryDark: Color,
    val accentWarm: Color,
    val accentWarmForeground: Color,
    val buttonFillHover: Color,
    val destructive: Color,
    val destructiveForeground: Color,
    val destructiveText: Color,
    val warning: Color,
    val warningForeground: Color,
    val codeBg: Color,
    val codeBorder: Color,
    val brandGradientStart: Color,
    val brandGradientEnd: Color,
)

// Exact compile-time mirrors of shared/config/design_tokens.json (verified by CI).
object MyrmLightTokens {
    // TOKEN_PALETTE_LIGHT_BEGIN
    val Background = Color(0xFFFDFDFB)
    val Foreground = Color(0xFF0A0A0A)
    val Card = Color(0xFFFFFFFF)
    val Popover = Color(0xFFFFFFFF)
    val Secondary = Color(0xFFF6F6F1)
    val Muted = Color(0xACEDEDEA)
    val MutedForeground = Color(0x990A0A0A)
    val Border = Color(0xFFECEAE4)
    val Input = Color(0xFFEFEFE9)
    val Primary = Color(0xFF6799A0)
    val PrimaryForeground = Color(0xFFFBFBF8)
    val PrimaryHover = Color(0xFF4A7D84)
    val PrimaryDark = Color(0xFF10505A)
    val AccentWarm = Color(0xFFE07830)
    val AccentWarmForeground = Color(0xFFFFFAF5)
    val ButtonFillHover = Color(0xFFC96A28)
    val Destructive = Color(0xFFEE4343)
    val DestructiveForeground = Color(0xFFFBFBF8)
    val DestructiveText = Color(0xFFB91C1C)
    val Warning = Color(0xFF915C00)
    val WarningForeground = Color(0xFFFFFDF5)
    val CodeBg = Color(0xFFF4F3EE)
    val CodeBorder = Color(0xFFECEAE4)
    // TOKEN_PALETTE_LIGHT_END
}

object MyrmDarkTokens {
    // TOKEN_PALETTE_DARK_BEGIN
    val Background = Color(0xFF0A0A0A)
    val Foreground = Color(0xFFFBFBF8)
    val Card = Color(0xFF191919)
    val Popover = Color(0xFF272727)
    val Secondary = Color(0xFF111111)
    val Muted = Color(0xFF1C1C1C)
    val MutedForeground = Color(0x99FBFBF8)
    val Border = Color(0xFF252320)
    val Input = Color(0xFF1C1C1C)
    val Primary = Color(0xFF6BA3AA)
    val PrimaryForeground = Color(0xFF0A0A0A)
    val PrimaryHover = Color(0xFF7EB5BC)
    val PrimaryDark = Color(0xFF588E95)
    val AccentWarm = Color(0xFFF5B868)
    val AccentWarmForeground = Color(0xFF1A1208)
    val ButtonFillHover = Color(0xFFFFC47A)
    val Destructive = Color(0xFF801D1D)
    val DestructiveForeground = Color(0xFFFBFBF8)
    val DestructiveText = Color(0xFFF87171)
    val Warning = Color(0xFFE3A82B)
    val WarningForeground = Color(0xFF1A1208)
    val CodeBg = Color(0xFF141413)
    val CodeBorder = Color(0xFF252320)
    // TOKEN_PALETTE_DARK_END
}

object MyrmBrandGradient {
    // TOKEN_GRADIENT_BEGIN
    val Start = Color(0xFF6799A0)
    val End = Color(0xFFE07830)
    // TOKEN_GRADIENT_END
}

object MyrmRadii {
    val Sm = 8.dp
    val Md = 12.dp
    val Lg = 16.dp
    val Xl = 24.dp
}

val LightMyrmPalette =
    MyrmPalette(
        isDark = false,
        background = MyrmLightTokens.Background,
        foreground = MyrmLightTokens.Foreground,
        card = MyrmLightTokens.Card,
        popover = MyrmLightTokens.Popover,
        secondary = MyrmLightTokens.Secondary,
        muted = MyrmLightTokens.Muted,
        mutedForeground = MyrmLightTokens.MutedForeground,
        border = MyrmLightTokens.Border,
        input = MyrmLightTokens.Input,
        primary = MyrmLightTokens.Primary,
        primaryForeground = MyrmLightTokens.PrimaryForeground,
        primaryHover = MyrmLightTokens.PrimaryHover,
        primaryDark = MyrmLightTokens.PrimaryDark,
        accentWarm = MyrmLightTokens.AccentWarm,
        accentWarmForeground = MyrmLightTokens.AccentWarmForeground,
        buttonFillHover = MyrmLightTokens.ButtonFillHover,
        destructive = MyrmLightTokens.Destructive,
        destructiveForeground = MyrmLightTokens.DestructiveForeground,
        destructiveText = MyrmLightTokens.DestructiveText,
        warning = MyrmLightTokens.Warning,
        warningForeground = MyrmLightTokens.WarningForeground,
        codeBg = MyrmLightTokens.CodeBg,
        codeBorder = MyrmLightTokens.CodeBorder,
        brandGradientStart = MyrmBrandGradient.Start,
        brandGradientEnd = MyrmBrandGradient.End,
    )

val DarkMyrmPalette =
    MyrmPalette(
        isDark = true,
        background = MyrmDarkTokens.Background,
        foreground = MyrmDarkTokens.Foreground,
        card = MyrmDarkTokens.Card,
        popover = MyrmDarkTokens.Popover,
        secondary = MyrmDarkTokens.Secondary,
        muted = MyrmDarkTokens.Muted,
        mutedForeground = MyrmDarkTokens.MutedForeground,
        border = MyrmDarkTokens.Border,
        input = MyrmDarkTokens.Input,
        primary = MyrmDarkTokens.Primary,
        primaryForeground = MyrmDarkTokens.PrimaryForeground,
        primaryHover = MyrmDarkTokens.PrimaryHover,
        primaryDark = MyrmDarkTokens.PrimaryDark,
        accentWarm = MyrmDarkTokens.AccentWarm,
        accentWarmForeground = MyrmDarkTokens.AccentWarmForeground,
        buttonFillHover = MyrmDarkTokens.ButtonFillHover,
        destructive = MyrmDarkTokens.Destructive,
        destructiveForeground = MyrmDarkTokens.DestructiveForeground,
        destructiveText = MyrmDarkTokens.DestructiveText,
        warning = MyrmDarkTokens.Warning,
        warningForeground = MyrmDarkTokens.WarningForeground,
        codeBg = MyrmDarkTokens.CodeBg,
        codeBorder = MyrmDarkTokens.CodeBorder,
        brandGradientStart = MyrmBrandGradient.Start,
        brandGradientEnd = MyrmBrandGradient.End,
    )

private val MyrmLightColorScheme =
    lightColorScheme(
        primary = MyrmLightTokens.Primary,
        onPrimary = MyrmLightTokens.PrimaryForeground,
        primaryContainer = MyrmLightTokens.Secondary,
        onPrimaryContainer = MyrmLightTokens.PrimaryDark,
        secondary = MyrmLightTokens.AccentWarm,
        onSecondary = MyrmLightTokens.AccentWarmForeground,
        secondaryContainer = MyrmLightTokens.Secondary,
        onSecondaryContainer = MyrmLightTokens.Foreground,
        background = MyrmLightTokens.Background,
        onBackground = MyrmLightTokens.Foreground,
        surface = MyrmLightTokens.Card,
        onSurface = MyrmLightTokens.Foreground,
        surfaceVariant = MyrmLightTokens.Secondary,
        onSurfaceVariant = MyrmLightTokens.MutedForeground,
        outline = MyrmLightTokens.Border,
        outlineVariant = MyrmLightTokens.Border,
        error = MyrmLightTokens.Destructive,
        onError = MyrmLightTokens.DestructiveForeground,
    )

private val MyrmDarkColorScheme =
    darkColorScheme(
        primary = MyrmDarkTokens.Primary,
        onPrimary = MyrmDarkTokens.PrimaryForeground,
        primaryContainer = MyrmDarkTokens.Secondary,
        onPrimaryContainer = MyrmDarkTokens.Primary,
        secondary = MyrmDarkTokens.AccentWarm,
        onSecondary = MyrmDarkTokens.AccentWarmForeground,
        secondaryContainer = MyrmDarkTokens.Muted,
        onSecondaryContainer = MyrmDarkTokens.Foreground,
        background = MyrmDarkTokens.Background,
        onBackground = MyrmDarkTokens.Foreground,
        surface = MyrmDarkTokens.Card,
        onSurface = MyrmDarkTokens.Foreground,
        surfaceVariant = MyrmDarkTokens.Muted,
        onSurfaceVariant = MyrmDarkTokens.MutedForeground,
        outline = MyrmDarkTokens.Border,
        outlineVariant = MyrmDarkTokens.Border,
        error = MyrmDarkTokens.Destructive,
        onError = MyrmDarkTokens.DestructiveForeground,
    )

private val MyrmShapes =
    Shapes(
        small = RoundedCornerShape(MyrmRadii.Sm),
        medium = RoundedCornerShape(MyrmRadii.Md),
        large = RoundedCornerShape(MyrmRadii.Lg),
        extraLarge = RoundedCornerShape(MyrmRadii.Xl),
    )

val LocalMyrmPalette = staticCompositionLocalOf { LightMyrmPalette }

object MyrmThemeTokens {
    val colors: MyrmPalette
        @Composable
        @ReadOnlyComposable
        get() = LocalMyrmPalette.current
}

fun resolveIsDark(mode: AppearanceMode, systemDark: Boolean): Boolean =
    when (mode) {
        AppearanceMode.SYSTEM -> systemDark
        AppearanceMode.LIGHT -> false
        AppearanceMode.DARK -> true
    }

@Composable
fun MyrmTheme(
    mode: AppearanceMode = AppearanceMode.SYSTEM,
    content: @Composable () -> Unit,
) {
    val isDark = resolveIsDark(mode, isSystemInDarkTheme())
    val palette = if (isDark) DarkMyrmPalette else LightMyrmPalette
    val colorScheme = if (isDark) MyrmDarkColorScheme else MyrmLightColorScheme
    CompositionLocalProvider(LocalMyrmPalette provides palette) {
        MaterialTheme(
            colorScheme = colorScheme,
            shapes = MyrmShapes,
            content = content,
        )
    }
}
