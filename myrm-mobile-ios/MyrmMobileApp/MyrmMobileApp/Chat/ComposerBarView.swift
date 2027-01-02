// [INPUT] Composer text binding, streaming/busy flags and send/stop callbacks.
// [OUTPUT] Editorial rounded composer bar with teal send button and stop toggle.
// [POS] Bottom input bar for `ChatCanvasView`; disables double-tap while spawning.

import SwiftUI

struct ComposerBarView: View {
    @Binding var text: String
    let isStreaming: Bool
    let isBusy: Bool
    let language: AppLanguage
    let onSend: () -> Void
    let onStop: () -> Void
    @Environment(\.myrmPalette) private var palette

    private var canSend: Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !isBusy
    }

    var body: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField(
                L10n.text("chat.composer_placeholder", language: language),
                text: $text,
                axis: .vertical
            )
            .lineLimit(1...5)
            .font(.system(size: 15))
            .foregroundStyle(palette.foreground)
            .padding(.vertical, 8)

            if isStreaming {
                HStack(spacing: 6) {
                    if canSend {
                        Button(action: onSend) {
                            Image(systemName: "arrow.up")
                                .font(.system(size: 15, weight: .semibold))
                                .foregroundStyle(palette.primaryForeground)
                                .frame(width: 36, height: 36)
                                .background(palette.primary, in: Circle())
                        }
                        .accessibilityLabel(L10n.text("chat.send", language: language))
                    }
                    Button(action: onStop) {
                        Image(systemName: "stop.fill")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(palette.foreground)
                            .frame(width: 36, height: 36)
                            .background(palette.secondary, in: Circle())
                    }
                    .accessibilityLabel(L10n.text("chat.stop", language: language))
                }
            } else {
                Button(action: onSend) {
                    Image(systemName: "arrow.up")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(canSend ? palette.primaryForeground : palette.mutedForeground)
                        .frame(width: 36, height: 36)
                        .background(canSend ? palette.primary : palette.secondary, in: Circle())
                }
                .disabled(!canSend)
                .accessibilityLabel(L10n.text("chat.send", language: language))
            }
        }
        .padding(.leading, 16)
        .padding(.trailing, 6)
        .padding(.vertical, 6)
        .background(palette.card)
        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.xl, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: MyrmRadii.xl, style: .continuous)
                .stroke(palette.border, lineWidth: 1)
        )
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }
}
