// [INPUT] `TurnProgressState` active tools and latest status summary.
// [OUTPUT] Collapsible tool execution capsule tucked cleanly at the top of the message stream.
// [POS] Compact inline progress disclosure inside `ChatCanvasView`.

import MyrmMobileKit
import SwiftUI

struct ToolProgressPillView: View {
    let progress: TurnProgressState
    let language: AppLanguage
    @Environment(\.myrmPalette) private var palette
    @State private var expanded = false

    private var entries: [String] {
        var list = progress.activeTools
        if let last = progress.lastStatusText, !last.isEmpty {
            list.append(last)
        }
        return Array(list.suffix(5))
    }

    var body: some View {
        if !entries.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Button {
                    withAnimation(.easeInOut(duration: 0.18)) {
                        expanded.toggle()
                    }
                } label: {
                    HStack {
                        Text("\(L10n.text("chat.tools_title", language: language)) · \(entries.count)")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(palette.mutedForeground)
                        Spacer()
                        Image(systemName: expanded ? "chevron.down" : "chevron.right")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(palette.mutedForeground)
                    }
                }
                .buttonStyle(.plain)

                if expanded {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(Array(entries.enumerated()), id: \.offset) { _, item in
                            Text(item)
                                .font(.system(size: 12))
                                .foregroundStyle(palette.foreground)
                        }
                    }
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(palette.secondary)
            .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous)
                    .stroke(palette.border, lineWidth: 1)
            )
        }
    }
}
