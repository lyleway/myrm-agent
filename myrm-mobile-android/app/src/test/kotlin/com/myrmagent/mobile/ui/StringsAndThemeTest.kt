package com.myrmagent.mobile.ui

import androidx.compose.ui.graphics.Color
import com.myrmagent.mobile.ui.i18n.AppLanguage
import com.myrmagent.mobile.ui.i18n.Strings
import com.myrmagent.mobile.ui.theme.AppearanceMode
import com.myrmagent.mobile.ui.theme.DarkMyrmPalette
import com.myrmagent.mobile.ui.theme.LightMyrmPalette
import com.myrmagent.mobile.ui.theme.resolveIsDark
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class StringsAndThemeTest {
    @Test
    fun bilingualTablesHaveStrictKeyParity() {
        assertEquals(Strings.zh.keys, Strings.en.keys)
        assertTrue(Strings.zh.size >= 80)
        assertEquals("Myrm", Strings.text("app.name", isChinese = true))
        assertEquals("Scan to connect", Strings.text("onboarding.scan_cta", isChinese = false))
    }

    @Test
    fun languageAndAppearanceResolutionHonorOverrides() {
        assertTrue(AppLanguage.ZH.resolveIsChinese("en"))
        assertFalse(AppLanguage.EN.resolveIsChinese("zh"))
        assertTrue(AppLanguage.SYSTEM.resolveIsChinese("zh-Hans"))
        assertFalse(AppLanguage.SYSTEM.resolveIsChinese("en-US"))
        assertEquals(AppearanceMode.DARK, AppearanceMode.fromStorage("dark"))
        assertEquals(AppearanceMode.SYSTEM, AppearanceMode.fromStorage("unknown"))
        assertFalse(resolveIsDark(AppearanceMode.LIGHT, systemDark = true))
        assertTrue(resolveIsDark(AppearanceMode.DARK, systemDark = false))
        assertTrue(resolveIsDark(AppearanceMode.SYSTEM, systemDark = true))
    }

    @Test
    fun lightAndDarkPalettesUseDistinctBrandSurfaces() {
        assertFalse(LightMyrmPalette.isDark)
        assertTrue(DarkMyrmPalette.isDark)
        assertNotEquals(LightMyrmPalette.background, DarkMyrmPalette.background)
        assertNotEquals(LightMyrmPalette.primary, DarkMyrmPalette.primary)
        assertEquals(Color(0xFFFDFDFB), LightMyrmPalette.background)
        assertEquals(Color(0xFF0A0A0A), DarkMyrmPalette.background)
    }
}
