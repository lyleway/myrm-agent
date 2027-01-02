package com.myrmagent.mobile

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import com.myrmagent.mobile.ui.MyrmApp
import com.myrmagent.mobile.ui.MyrmTheme
import com.myrmagent.mobile.ui.MyrmViewModel

class MainActivity : ComponentActivity() {
    private val viewModel: MyrmViewModel by viewModels { MyrmViewModel.factory(applicationContext) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MyrmTheme {
                MyrmApp(viewModel)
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
