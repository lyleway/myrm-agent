package com.myrmagent.mobile

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.ui.MyrmViewModel
import com.myrmagent.mobile.ui.i18n.ProvideAppLanguage
import com.myrmagent.mobile.ui.shell.MyrmShell
import com.myrmagent.mobile.ui.theme.MyrmTheme
import com.myrmagent.mobile.ui.theme.resolveIsDark

class MainActivity : ComponentActivity() {
    private val viewModel: MyrmViewModel by viewModels { MyrmViewModel.factory(applicationContext) }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setContent {
            val themeMode by viewModel.themeMode.collectAsStateWithLifecycle()
            val language by viewModel.language.collectAsStateWithLifecycle()
            val isDark = resolveIsDark(themeMode, isSystemInDarkTheme())
            DisposableEffect(isDark) {
                val barStyle =
                    if (isDark) {
                        SystemBarStyle.dark(Color.TRANSPARENT)
                    } else {
                        SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT)
                    }
                enableEdgeToEdge(statusBarStyle = barStyle, navigationBarStyle = barStyle)
                onDispose {}
            }
            MyrmTheme(mode = themeMode) {
                ProvideAppLanguage(language = language) {
                    MyrmShell(viewModel)
                }
            }
        }
        handleIncomingIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingIntent(intent)
    }

    private fun handleIncomingIntent(intent: Intent?) {
        val current = intent ?: return
        val link =
            when (current.action) {
                Intent.ACTION_VIEW -> current.dataString
                Intent.ACTION_SEND ->
                    current.getStringExtra(Intent.EXTRA_TEXT)
                        ?.lineSequence()
                        ?.map { it.trim() }
                        ?.firstOrNull { it.startsWith("https://") || it.startsWith("http://") }
                else -> null
            }?.takeIf { it.isNotBlank() } ?: return
        viewModel.acceptPairingIntent(link)
    }
}
