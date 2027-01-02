package com.myrmagent.mobile.ui

import android.os.SystemClock
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.MultiFormatReader
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.HybridBinarizer
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/** Native CameraX + ZXing QR scanner used by Settings to pair a host from a desktop pairing QR code. */
@Composable
fun PairingQrScanner(
    onDecoded: (String) -> Unit,
    onUnavailable: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val previewView = remember { PreviewView(context).apply { scaleType = PreviewView.ScaleType.FILL_CENTER } }
    AndroidView(factory = { previewView }, modifier = modifier)
    DisposableEffect(lifecycleOwner) {
        val executor = Executors.newSingleThreadExecutor()
        val mainExecutor = ContextCompat.getMainExecutor(context)
        val future = ProcessCameraProvider.getInstance(context)
        var active = true
        var provider: ProcessCameraProvider? = null
        val decoded = AtomicBoolean(false)
        future.addListener({
            if (!active) return@addListener
            try {
                val cameraProvider = future.get()
                provider = cameraProvider
                val preview =
                    Preview.Builder().build().also { it.setSurfaceProvider(previewView.surfaceProvider) }
                val analysis =
                    ImageAnalysis.Builder()
                        .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                        .build()
                analysis.setAnalyzer(
                    executor,
                    QrCodeAnalyzer { value ->
                        if (decoded.compareAndSet(false, true)) {
                            mainExecutor.execute { if (active) onDecoded(value) }
                        }
                    },
                )
                cameraProvider.unbindAll()
                cameraProvider.bindToLifecycle(
                    lifecycleOwner,
                    CameraSelector.DEFAULT_BACK_CAMERA,
                    preview,
                    analysis,
                )
            } catch (error: Throwable) {
                if (active) {
                    mainExecutor.execute {
                        if (active) onUnavailable(error.message ?: "Camera unavailable")
                    }
                }
            }
        }, mainExecutor)
        onDispose {
            active = false
            runCatching { provider?.unbindAll() }
            executor.shutdown()
        }
    }
}

private class QrCodeAnalyzer(private val onDecoded: (String) -> Unit) : ImageAnalysis.Analyzer {
    private val reader =
        MultiFormatReader().apply {
            setHints(
                mapOf<DecodeHintType, Any>(
                    DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE),
                    DecodeHintType.TRY_HARDER to true,
                ),
            )
        }
    private var lastAttemptAt = 0L

    override fun analyze(image: ImageProxy) {
        try {
            val now = SystemClock.elapsedRealtime()
            if (now - lastAttemptAt < DECODE_INTERVAL_MS) return
            lastAttemptAt = now
            val text = runCatching { decode(image) }.getOrNull()
            if (!text.isNullOrBlank()) onDecoded(text)
        } finally {
            image.close()
        }
    }

    private fun decode(image: ImageProxy): String? {
        val plane = image.planes.firstOrNull() ?: return null
        val width = image.width
        val height = image.height
        if (width <= 0 || height <= 0) return null
        val buffer = plane.buffer
        buffer.rewind()
        val rowStride = plane.rowStride
        val luminance = ByteArray(width * height)
        if (rowStride == width) {
            buffer.get(luminance, 0, minOf(luminance.size, buffer.remaining()))
        } else {
            val row = ByteArray(rowStride)
            for (y in 0 until height) {
                val remaining = buffer.remaining()
                if (remaining <= 0) break
                val read = minOf(rowStride, remaining)
                buffer.get(row, 0, read)
                System.arraycopy(row, 0, luminance, y * width, minOf(width, read))
            }
        }
        val source = PlanarYUVLuminanceSource(luminance, width, height, 0, 0, width, height, false)
        val bitmap = BinaryBitmap(HybridBinarizer(source))
        return try {
            reader.decodeWithState(bitmap).text
        } catch (_: ReaderException) {
            null
        } finally {
            reader.reset()
        }
    }

    private companion object {
        const val DECODE_INTERVAL_MS = 250L
    }
}
