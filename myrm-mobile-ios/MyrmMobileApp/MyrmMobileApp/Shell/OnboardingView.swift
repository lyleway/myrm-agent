// [INPUT] Pairing input binding, notice feedback and QR scan/connect callbacks.
// [OUTPUT] Branded warm-paper/charcoal onboarding view with teal-orange geometric emblem and 3-step guide.
// [POS] Shown before any computer is paired; keeps raw link paste collapsed as a quiet fallback.

import SwiftUI

struct OnboardingView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.myrmPalette) private var palette
    let onOpenScanner: () -> Void
    @State private var showManual = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                Spacer(minLength: 16)
                brandMark

                VStack(alignment: .leading, spacing: 12) {
                    Text(model.localized("onboarding.eyebrow"))
                        .font(.system(size: 13, weight: .semibold))
                        .tracking(0.6)
                        .foregroundStyle(palette.primary)
                    Text(model.localized("onboarding.title"))
                        .font(.system(size: 32, weight: .semibold))
                        .foregroundStyle(palette.foreground)
                        .lineSpacing(4)
                    Text(model.localized("onboarding.subtitle"))
                        .font(.system(size: 15))
                        .foregroundStyle(palette.mutedForeground)
                        .lineSpacing(4)
                }

                VStack(alignment: .leading, spacing: 14) {
                    stepRow("1", text: model.localized("onboarding.step1"))
                    stepRow("2", text: model.localized("onboarding.step2"))
                    stepRow("3", text: model.localized("onboarding.step3"))
                }
                .padding(18)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(palette.card)
                .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )

                if let message = model.errorMessage ?? model.infoMessage {
                    Text(message)
                        .font(.system(size: 13))
                        .foregroundStyle(model.errorMessage != nil ? palette.destructiveText : palette.primary)
                }

                VStack(spacing: 10) {
                    Button(action: onOpenScanner) {
                        HStack(spacing: 8) {
                            Image(systemName: "qrcode.viewfinder")
                                .font(.system(size: 17, weight: .medium))
                            Text(model.localized("onboarding.scan_cta"))
                                .font(.system(size: 15, weight: .semibold))
                        }
                        .frame(maxWidth: .infinity)
                        .frame(height: 52)
                        .background(palette.accentWarm)
                        .foregroundStyle(palette.accentWarmForeground)
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
                    }
                    .buttonStyle(.plain)

                    Button {
                        withAnimation(.easeInOut(duration: 0.2)) {
                            showManual.toggle()
                        }
                    } label: {
                        Text(model.localized("onboarding.manual_toggle"))
                            .font(.system(size: 13))
                            .foregroundStyle(palette.mutedForeground)
                            .padding(.vertical, 6)
                    }

                    if showManual {
                        VStack(spacing: 10) {
                            TextField(
                                model.localized("onboarding.manual_hint"),
                                text: $model.pairingLinkInput,
                                axis: .vertical
                            )
                            .lineLimit(2...4)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .padding(12)
                            .background(palette.card)
                            .foregroundStyle(palette.foreground)
                            .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous)
                                    .stroke(palette.border, lineWidth: 1)
                            )

                            Button {
                                Task { await model.pairHost() }
                            } label: {
                                Text(model.localized("onboarding.manual_connect"))
                                    .font(.system(size: 14, weight: .medium))
                                    .frame(maxWidth: .infinity)
                                    .frame(height: 44)
                                    .foregroundStyle(palette.foreground)
                                    .background(palette.card)
                                    .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous)
                                            .stroke(palette.border, lineWidth: 1)
                                    )
                            }
                            .disabled(model.pairingLinkInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || model.isBusy)
                        }
                    }
                }
            }
            .padding(.horizontal, 28)
            .padding(.vertical, 24)
        }
        .background(palette.background.ignoresSafeArea())
    }

    private func stepRow(_ number: String, text: String) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Text(number)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(palette.primary)
                .frame(width: 22, height: 22)
                .background(palette.secondary, in: Circle())
                .overlay(Circle().stroke(palette.border, lineWidth: 1))
            Text(text)
                .font(.system(size: 14))
                .foregroundStyle(palette.foreground)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var brandMark: some View {
        ZStack {
            RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                .fill(palette.card)
                .overlay(
                    RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )
            Canvas { context, size in
                let rect = CGRect(x: 3, y: 3, width: size.width - 6, height: size.height - 6)
                var outer = Path()
                outer.addArc(
                    center: CGPoint(x: rect.midX, y: rect.midY),
                    radius: rect.width * 0.45,
                    startAngle: .degrees(-140),
                    endAngle: .degrees(70),
                    clockwise: false
                )
                let grad = GraphicsContext.Shading.linearGradient(
                    Gradient(colors: [palette.brandGradientStart, palette.brandGradientEnd]),
                    startPoint: .zero,
                    endPoint: CGPoint(x: size.width, y: size.height)
                )
                context.stroke(outer, with: grad, style: StrokeStyle(lineWidth: 5, lineCap: .round))

                var inner = Path()
                inner.addArc(
                    center: CGPoint(x: rect.midX, y: rect.midY),
                    radius: rect.width * 0.27,
                    startAngle: .degrees(95),
                    endAngle: .degrees(205),
                    clockwise: false
                )
                context.stroke(inner, with: .color(palette.primary), style: StrokeStyle(lineWidth: 4, lineCap: .round))

                let dot = CGRect(x: size.width * 0.65, y: size.height * 0.20, width: 7, height: 7)
                context.fill(Path(ellipseIn: dot), with: .color(palette.accentWarm))
            }
            .frame(width: 40, height: 40)
        }
        .frame(width: 64, height: 64)
    }
}
