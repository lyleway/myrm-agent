// [INPUT] Compile-time palette constants mirrored from `shared/config/design_tokens.json` and `AppearanceMode`.
// [OUTPUT] `MyrmTheme`, `MyrmPalette`, `MyrmRadii` and SwiftUI `EnvironmentValues.myrmPalette`.
// [POS] Single visual token source for the iOS app; zero runtime JSON parsing (verified by CI).

import SwiftUI

enum AppearanceMode: String, CaseIterable, Identifiable {
    case system
    case light
    case dark

    var id: String { rawValue }

    var preferredColorScheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }
}

extension Color {
    init(argb: UInt32) {
        let a = Double((argb >> 24) & 0xFF) / 255.0
        let r = Double((argb >> 16) & 0xFF) / 255.0
        let g = Double((argb >> 8) & 0xFF) / 255.0
        let b = Double(argb & 0xFF) / 255.0
        self.init(.sRGB, red: r, green: g, blue: b, opacity: a)
    }
}

enum MyrmLightTokens {
    // TOKEN_PALETTE_LIGHT_BEGIN
    static let background = Color(argb: 0xFFFDFDFB)
    static let foreground = Color(argb: 0xFF0A0A0A)
    static let card = Color(argb: 0xFFFFFFFF)
    static let popover = Color(argb: 0xFFFFFFFF)
    static let secondary = Color(argb: 0xFFF6F6F1)
    static let muted = Color(argb: 0xACEDEDEA)
    static let mutedForeground = Color(argb: 0x990A0A0A)
    static let border = Color(argb: 0xFFECEAE4)
    static let input = Color(argb: 0xFFEFEFE9)
    static let primary = Color(argb: 0xFF6799A0)
    static let primaryForeground = Color(argb: 0xFFFBFBF8)
    static let primaryHover = Color(argb: 0xFF4A7D84)
    static let primaryDark = Color(argb: 0xFF10505A)
    static let accentWarm = Color(argb: 0xFFE07830)
    static let accentWarmForeground = Color(argb: 0xFFFFFAF5)
    static let buttonFillHover = Color(argb: 0xFFC96A28)
    static let destructive = Color(argb: 0xFFEE4343)
    static let destructiveForeground = Color(argb: 0xFFFBFBF8)
    static let destructiveText = Color(argb: 0xFFB91C1C)
    static let warning = Color(argb: 0xFF915C00)
    static let warningForeground = Color(argb: 0xFFFFFDF5)
    static let codeBg = Color(argb: 0xFFF4F3EE)
    static let codeBorder = Color(argb: 0xFFECEAE4)
    // TOKEN_PALETTE_LIGHT_END
}

enum MyrmDarkTokens {
    // TOKEN_PALETTE_DARK_BEGIN
    static let background = Color(argb: 0xFF0A0A0A)
    static let foreground = Color(argb: 0xFFFBFBF8)
    static let card = Color(argb: 0xFF191919)
    static let popover = Color(argb: 0xFF272727)
    static let secondary = Color(argb: 0xFF111111)
    static let muted = Color(argb: 0xFF1C1C1C)
    static let mutedForeground = Color(argb: 0x99FBFBF8)
    static let border = Color(argb: 0xFF252320)
    static let input = Color(argb: 0xFF1C1C1C)
    static let primary = Color(argb: 0xFF6BA3AA)
    static let primaryForeground = Color(argb: 0xFF0A0A0A)
    static let primaryHover = Color(argb: 0xFF7EB5BC)
    static let primaryDark = Color(argb: 0xFF588E95)
    static let accentWarm = Color(argb: 0xFFF5B868)
    static let accentWarmForeground = Color(argb: 0xFF1A1208)
    static let buttonFillHover = Color(argb: 0xFFFFC47A)
    static let destructive = Color(argb: 0xFF801D1D)
    static let destructiveForeground = Color(argb: 0xFFFBFBF8)
    static let destructiveText = Color(argb: 0xFFF87171)
    static let warning = Color(argb: 0xFFE3A82B)
    static let warningForeground = Color(argb: 0xFF1A1208)
    static let codeBg = Color(argb: 0xFF141413)
    static let codeBorder = Color(argb: 0xFF252320)
    // TOKEN_PALETTE_DARK_END
}

enum MyrmBrandGradient {
    // TOKEN_GRADIENT_BEGIN
    static let start = Color(argb: 0xFF6799A0)
    static let end = Color(argb: 0xFFE07830)
    // TOKEN_GRADIENT_END
}

enum MyrmRadii {
    static let sm: CGFloat = 8
    static let md: CGFloat = 12
    static let lg: CGFloat = 16
    static let xl: CGFloat = 24
}

struct MyrmPalette {
    let isDark: Bool
    let background: Color
    let foreground: Color
    let card: Color
    let popover: Color
    let secondary: Color
    let muted: Color
    let mutedForeground: Color
    let border: Color
    let input: Color
    let primary: Color
    let primaryForeground: Color
    let primaryHover: Color
    let primaryDark: Color
    let accentWarm: Color
    let accentWarmForeground: Color
    let buttonFillHover: Color
    let destructive: Color
    let destructiveForeground: Color
    let destructiveText: Color
    let warning: Color
    let warningForeground: Color
    let codeBg: Color
    let codeBorder: Color
    let brandGradientStart: Color
    let brandGradientEnd: Color

    static let light = MyrmPalette(
        isDark: false,
        background: MyrmLightTokens.background,
        foreground: MyrmLightTokens.foreground,
        card: MyrmLightTokens.card,
        popover: MyrmLightTokens.popover,
        secondary: MyrmLightTokens.secondary,
        muted: MyrmLightTokens.muted,
        mutedForeground: MyrmLightTokens.mutedForeground,
        border: MyrmLightTokens.border,
        input: MyrmLightTokens.input,
        primary: MyrmLightTokens.primary,
        primaryForeground: MyrmLightTokens.primaryForeground,
        primaryHover: MyrmLightTokens.primaryHover,
        primaryDark: MyrmLightTokens.primaryDark,
        accentWarm: MyrmLightTokens.accentWarm,
        accentWarmForeground: MyrmLightTokens.accentWarmForeground,
        buttonFillHover: MyrmLightTokens.buttonFillHover,
        destructive: MyrmLightTokens.destructive,
        destructiveForeground: MyrmLightTokens.destructiveForeground,
        destructiveText: MyrmLightTokens.destructiveText,
        warning: MyrmLightTokens.warning,
        warningForeground: MyrmLightTokens.warningForeground,
        codeBg: MyrmLightTokens.codeBg,
        codeBorder: MyrmLightTokens.codeBorder,
        brandGradientStart: MyrmBrandGradient.start,
        brandGradientEnd: MyrmBrandGradient.end
    )

    static let dark = MyrmPalette(
        isDark: true,
        background: MyrmDarkTokens.background,
        foreground: MyrmDarkTokens.foreground,
        card: MyrmDarkTokens.card,
        popover: MyrmDarkTokens.popover,
        secondary: MyrmDarkTokens.secondary,
        muted: MyrmDarkTokens.muted,
        mutedForeground: MyrmDarkTokens.mutedForeground,
        border: MyrmDarkTokens.border,
        input: MyrmDarkTokens.input,
        primary: MyrmDarkTokens.primary,
        primaryForeground: MyrmDarkTokens.primaryForeground,
        primaryHover: MyrmDarkTokens.primaryHover,
        primaryDark: MyrmDarkTokens.primaryDark,
        accentWarm: MyrmDarkTokens.accentWarm,
        accentWarmForeground: MyrmDarkTokens.accentWarmForeground,
        buttonFillHover: MyrmDarkTokens.buttonFillHover,
        destructive: MyrmDarkTokens.destructive,
        destructiveForeground: MyrmDarkTokens.destructiveForeground,
        destructiveText: MyrmDarkTokens.destructiveText,
        warning: MyrmDarkTokens.warning,
        warningForeground: MyrmDarkTokens.warningForeground,
        codeBg: MyrmDarkTokens.codeBg,
        codeBorder: MyrmDarkTokens.codeBorder,
        brandGradientStart: MyrmBrandGradient.start,
        brandGradientEnd: MyrmBrandGradient.end
    )

    static func forScheme(_ scheme: ColorScheme) -> MyrmPalette {
        scheme == .dark ? .dark : .light
    }
}

private struct MyrmPaletteKey: EnvironmentKey {
    static let defaultValue: MyrmPalette = .light
}

extension EnvironmentValues {
    var myrmPalette: MyrmPalette {
        get { self[MyrmPaletteKey.self] }
        set { self[MyrmPaletteKey.self] = newValue }
    }
}
