package com.myrmagent.mobile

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
    }
}
