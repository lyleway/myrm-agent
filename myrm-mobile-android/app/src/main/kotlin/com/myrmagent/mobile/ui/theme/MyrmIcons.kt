package com.myrmagent.mobile.ui.theme

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.unit.dp

// Lightweight hand-drawn 24dp stroke icons; avoids material-icons-extended (~20 MB DEX).
object MyrmIcons {
    private fun strokeIcon(name: String, draw: ImageVector.Builder.() -> Unit): ImageVector =
        ImageVector.Builder(
            name = name,
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        ).apply(draw).build()

    private fun ImageVector.Builder.strokePath(vararg segments: String) {
        val stroke = SolidColor(Color.Black)
        for (data in segments) {
            path(
                fill = null,
                stroke = stroke,
                strokeLineWidth = 1.8f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                parseSvgSubpath(data)
            }
        }
    }

    private fun androidx.compose.ui.graphics.vector.PathBuilder.parseSvgSubpath(data: String) {
        val tokens = data.trim().split(Regex("\\s+"))
        var i = 0
        while (i < tokens.size) {
            when (tokens[i]) {
                "M" -> { moveTo(tokens[i + 1].toFloat(), tokens[i + 2].toFloat()); i += 3 }
                "L" -> { lineTo(tokens[i + 1].toFloat(), tokens[i + 2].toFloat()); i += 3 }
                "H" -> { horizontalLineTo(tokens[i + 1].toFloat()); i += 2 }
                "V" -> { verticalLineTo(tokens[i + 1].toFloat()); i += 2 }
                "Q" -> {
                    quadTo(
                        tokens[i + 1].toFloat(),
                        tokens[i + 2].toFloat(),
                        tokens[i + 3].toFloat(),
                        tokens[i + 4].toFloat(),
                    )
                    i += 5
                }
                "Z" -> { close(); i += 1 }
                else -> i += 1
            }
        }
    }

    val Menu: ImageVector by lazy {
        strokeIcon("MyrmMenu") { strokePath("M 4 7 H 20", "M 4 12 H 16", "M 4 17 H 20") }
    }

    val Plus: ImageVector by lazy {
        strokeIcon("MyrmPlus") { strokePath("M 12 5 V 19", "M 5 12 H 19") }
    }

    val Send: ImageVector by lazy {
        strokeIcon("MyrmSend") { strokePath("M 12 19 V 6", "M 6.5 11.5 L 12 6 L 17.5 11.5") }
    }

    val Stop: ImageVector by lazy {
        strokeIcon("MyrmStop") {
            path(fill = SolidColor(Color.Black)) {
                moveTo(7f, 7f)
                horizontalLineTo(17f)
                verticalLineTo(17f)
                horizontalLineTo(7f)
                close()
            }
        }
    }

    val Copy: ImageVector by lazy {
        strokeIcon("MyrmCopy") {
            strokePath(
                "M 9 9 H 18 Q 19 9 19 10 V 19 Q 19 20 18 20 H 10 Q 9 20 9 19 Z",
                "M 15 9 V 6 Q 15 5 14 5 H 6 Q 5 5 5 6 V 14 Q 5 15 6 15 H 9",
            )
        }
    }

    val Check: ImageVector by lazy {
        strokeIcon("MyrmCheck") { strokePath("M 5 12.5 L 10 17.5 L 19 7") }
    }

    val Close: ImageVector by lazy {
        strokeIcon("MyrmClose") { strokePath("M 6 6 L 18 18", "M 18 6 L 6 18") }
    }

    val QrCode: ImageVector by lazy {
        strokeIcon("MyrmQrCode") {
            strokePath(
                "M 4 4 H 10 V 10 H 4 Z",
                "M 14 4 H 20 V 10 H 14 Z",
                "M 4 14 H 10 V 20 H 4 Z",
                "M 14 14 H 17 V 17",
                "M 20 14 V 20 H 14",
            )
        }
    }

    val Settings: ImageVector by lazy {
        strokeIcon("MyrmSettings") {
            strokePath(
                "M 4 7 H 10",
                "M 14 7 H 20",
                "M 10 5 H 14 V 9 H 10 Z",
                "M 4 17 H 14",
                "M 18 17 H 20",
                "M 14 15 H 18 V 19 H 14 Z",
                "M 4 12 H 6",
                "M 10 12 H 20",
                "M 6 10 H 10 V 14 H 6 Z",
            )
        }
    }

    val Clock: ImageVector by lazy {
        strokeIcon("MyrmClock") {
            strokePath(
                "M 12 3 Q 21 3 21 12 Q 21 21 12 21 Q 3 21 3 12 Q 3 3 12 3 Z",
                "M 12 7 V 12 L 15.5 14",
            )
        }
    }

    val Shield: ImageVector by lazy {
        strokeIcon("MyrmShield") {
            strokePath("M 12 3 L 19 6 V 12 Q 19 17.5 12 21 Q 5 17.5 5 12 V 6 Z", "M 9 12 L 11 14 L 15.5 9.5")
        }
    }

    val Laptop: ImageVector by lazy {
        strokeIcon("MyrmLaptop") {
            strokePath("M 5 6 H 19 V 15 H 5 Z", "M 2.5 18 H 21.5")
        }
    }

    val Eye: ImageVector by lazy {
        strokeIcon("MyrmEye") {
            strokePath(
                "M 2.5 12 Q 12 4.5 21.5 12 Q 12 19.5 2.5 12 Z",
                "M 12 9.5 Q 14.5 9.5 14.5 12 Q 14.5 14.5 12 14.5 Q 9.5 14.5 9.5 12 Q 9.5 9.5 12 9.5 Z",
            )
        }
    }

    val ChevronRight: ImageVector by lazy {
        strokeIcon("MyrmChevronRight") { strokePath("M 9 6 L 15 12 L 9 18") }
    }

    val ChevronDown: ImageVector by lazy {
        strokeIcon("MyrmChevronDown") { strokePath("M 6 9 L 12 15 L 18 9") }
    }

    val Refresh: ImageVector by lazy {
        strokeIcon("MyrmRefresh") {
            strokePath("M 19 10 Q 17 5 11.5 5 Q 6 5 5 11", "M 5 14 Q 7 19 12.5 19 Q 18 19 19 13", "M 19 5 V 10 H 14")
        }
    }

    val ArrowDown: ImageVector by lazy {
        strokeIcon("MyrmArrowDown") { strokePath("M 12 5 V 18", "M 7 13 L 12 18 L 17 13") }
    }

    val Back: ImageVector by lazy {
        strokeIcon("MyrmBack") { strokePath("M 19 12 H 6", "M 11 7 L 6 12 L 11 17") }
    }

    val ExternalLink: ImageVector by lazy {
        strokeIcon("MyrmExternalLink") {
            strokePath("M 14 5 H 19 V 10", "M 19 5 L 11 13", "M 18 14 V 19 H 5 V 6 H 10")
        }
    }
}
