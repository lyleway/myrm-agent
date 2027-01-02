package com.myrmagent.mobile.ui.shell

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens

@Composable
fun OnboardingScreen(
    pairingInput: String,
    noticeText: String?,
    noticeIsError: Boolean,
    onPairingInputChange: (String) -> Unit,
    onApplyPairingLink: (String) -> Unit,
    onOpenScanner: () -> Unit,
    onCameraUnavailable: (String) -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    val context = LocalContext.current
    var showManual by remember { mutableStateOf(false) }

    val cameraLauncher =
        rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            if (granted) {
                onOpenScanner()
            } else {
                showManual = true
                onCameraUnavailable("onboarding.permission_fallback")
            }
        }

    fun requestScan() {
        val hasCamera = context.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY)
        if (!hasCamera) {
            showManual = true
            onCameraUnavailable("onboarding.camera_unavailable")
            return
        }
        val granted =
            ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
        if (granted) onOpenScanner() else cameraLauncher.launch(Manifest.permission.CAMERA)
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(palette.background)
            .statusBarsPadding()
            .navigationBarsPadding()
            .imePadding()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 28.dp, vertical = 32.dp),
        verticalArrangement = Arrangement.spacedBy(24.dp),
    ) {
        Spacer(Modifier.height(12.dp))
        BrandMark()
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(
                text = str("onboarding.eyebrow"),
                color = palette.primary,
                fontSize = 13.sp,
                fontWeight = FontWeight.SemiBold,
                letterSpacing = 0.6.sp,
            )
            Text(
                text = str("onboarding.title"),
                color = palette.foreground,
                fontSize = 32.sp,
                lineHeight = 40.sp,
                fontWeight = FontWeight.SemiBold,
            )
            Text(
                text = str("onboarding.subtitle"),
                color = palette.mutedForeground,
                fontSize = 15.sp,
                lineHeight = 23.sp,
            )
        }

        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(MyrmRadii.Lg))
                .background(palette.card)
                .border(1.dp, palette.border, RoundedCornerShape(MyrmRadii.Lg))
                .padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            StepRow(number = "1", text = str("onboarding.step1"))
            StepRow(number = "2", text = str("onboarding.step2"))
            StepRow(number = "3", text = str("onboarding.step3"))
        }

        if (!noticeText.isNullOrBlank()) {
            Text(
                text = noticeText,
                color = if (noticeIsError) palette.destructiveText else palette.primaryDark,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
        }

        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Button(
                onClick = ::requestScan,
                colors = ButtonDefaults.buttonColors(
                    containerColor = palette.accentWarm,
                    contentColor = palette.accentWarmForeground,
                ),
                shape = RoundedCornerShape(MyrmRadii.Md),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(52.dp),
            ) {
                Icon(MyrmIcons.QrCode, contentDescription = null, modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(8.dp))
                Text(str("onboarding.scan_cta"), fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            }

            TextButton(
                onClick = { showManual = !showManual },
                modifier = Modifier.align(Alignment.CenterHorizontally),
            ) {
                Text(str("onboarding.manual_toggle"), color = palette.mutedForeground, fontSize = 13.sp)
            }

            AnimatedVisibility(visible = showManual) {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedTextField(
                        value = pairingInput,
                        onValueChange = onPairingInputChange,
                        placeholder = { Text(str("onboarding.manual_hint"), fontSize = 13.sp) },
                        singleLine = false,
                        maxLines = 3,
                        shape = RoundedCornerShape(MyrmRadii.Md),
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedBorderColor = palette.primary,
                            unfocusedBorderColor = palette.border,
                            focusedContainerColor = palette.card,
                            unfocusedContainerColor = palette.card,
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedButton(
                        onClick = { onApplyPairingLink(pairingInput) },
                        enabled = pairingInput.isNotBlank(),
                        shape = RoundedCornerShape(MyrmRadii.Md),
                        modifier = Modifier.fillMaxWidth().height(46.dp),
                    ) {
                        Text(str("onboarding.manual_connect"), color = palette.foreground)
                    }
                }
            }
        }
    }
}

@Composable
private fun StepRow(number: String, text: String) {
    val palette = MyrmThemeTokens.colors
    Row(
        verticalAlignment = Alignment.Top,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(
            modifier = Modifier
                .size(22.dp)
                .background(palette.secondary, CircleShape)
                .border(1.dp, palette.border, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            Text(text = number, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = palette.primary)
        }
        Text(text = text, fontSize = 14.sp, lineHeight = 20.sp, color = palette.foreground, modifier = Modifier.weight(1f))
    }
}

@Composable
private fun BrandMark() {
    val palette = MyrmThemeTokens.colors
    Box(
        modifier = Modifier
            .size(64.dp)
            .clip(RoundedCornerShape(MyrmRadii.Lg))
            .background(palette.card)
            .border(1.dp, palette.border, RoundedCornerShape(MyrmRadii.Lg)),
        contentAlignment = Alignment.Center,
    ) {
        Canvas(modifier = Modifier.size(40.dp)) {
            val brush = Brush.linearGradient(listOf(palette.brandGradientStart, palette.brandGradientEnd))
            val stroke = Stroke(width = 6f, cap = StrokeCap.Round)
            drawArc(
                brush = brush,
                startAngle = -140f,
                sweepAngle = 210f,
                useCenter = false,
                topLeft = Offset(3f, 3f),
                size = Size(size.width - 6f, size.height - 6f),
                style = stroke,
            )
            drawArc(
                color = palette.primary,
                startAngle = 95f,
                sweepAngle = 110f,
                useCenter = false,
                topLeft = Offset(11f, 11f),
                size = Size(size.width - 22f, size.height - 22f),
                style = Stroke(width = 4.5f, cap = StrokeCap.Round),
            )
            drawCircle(
                color = palette.accentWarm,
                radius = 4.2f,
                center = Offset(size.width * 0.72f, size.height * 0.28f),
            )
        }
    }
}
