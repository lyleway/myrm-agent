// [INPUT] Chat empty-state spawn options and individual message lines.
// [OUTPUT] Empty-canvas agent/workspace chip picker and frameless markdown message rows.
// [POS] Content subviews for `ChatCanvasView`; offers read-only WebView preview only for real HTML fragments.

import MyrmMobileKit
import SwiftUI

struct EmptyChatCanvasView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.myrmPalette) private var palette

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Spacer()
            VStack(alignment: .leading, spacing: 8) {
                Text(model.localized("chat.empty_title"))
                    .font(.system(size: 26, weight: .semibold))
                    .foregroundStyle(palette.foreground)
                Text(model.localized("chat.empty_subtitle"))
                    .font(.system(size: 15))
                    .foregroundStyle(palette.mutedForeground)
            }

            if let agents = model.spawnOptions?.agents, !agents.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text(model.localized("chat.pick_agent"))
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(palette.mutedForeground)
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            ForEach(agents, id: \.id) { agent in
                                chip(label: agent.name, selected: model.spawnAgentID == agent.id) {
                                    model.spawnAgentID = agent.id
                                }
                            }
                        }
                    }
                }
            }

            VStack(alignment: .leading, spacing: 8) {
                Text(model.localized("chat.pick_project"))
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(palette.mutedForeground)
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        chip(label: model.localized("chat.project_none"), selected: model.spawnProjectID.isEmpty) {
                            model.spawnProjectID = ""
                        }
                        ForEach(model.activeHostProjects, id: \.id) { project in
                            chip(label: project.name, selected: model.spawnProjectID == project.id) {
                                model.spawnProjectID = project.id
                            }
                        }
                    }
                }
            }
            Spacer()
        }
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }

    private func chip(label: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(label)
                .font(.system(size: 13, weight: selected ? .medium : .regular))
                .padding(.horizontal, 14)
                .padding(.vertical, 8)
                .foregroundStyle(selected ? palette.primaryForeground : palette.foreground)
                .background(selected ? palette.primary : palette.card)
                .clipShape(Capsule())
                .overlay(
                    Capsule().stroke(selected ? palette.primary : palette.border, lineWidth: 1)
                )
        }
        .buttonStyle(.plain)
    }
}

struct ChatMessageRowView: View {
    let line: ChatLine
    let language: AppLanguage
    let onPreviewHTML: (String) -> Void
    @Environment(\.myrmPalette) private var palette

    var body: some View {
        if line.role == .user {
            HStack {
                Spacer(minLength: 48)
                Text(line.text)
                    .font(.system(size: 15))
                    .lineSpacing(3)
                    .foregroundStyle(palette.foreground)
                    .textSelection(.enabled)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(palette.secondary)
                    .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )
            }
        } else if line.role == .error {
            Text(line.text)
                .font(.system(size: 13))
                .foregroundStyle(palette.destructiveText)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(palette.destructive.opacity(0.08), in: RoundedRectangle(cornerRadius: MyrmRadii.md))
        } else {
            VStack(alignment: .leading, spacing: 8) {
                MarkdownView(text: line.text, language: language)
                if !line.streaming, MarkdownParser.looksLikeHTMLFragment(line.text) {
                    Button {
                        onPreviewHTML(MarkdownParser.extractHTMLPreviewSource(line.text))
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "eye")
                                .font(.system(size: 12))
                            Text(L10n.text("chat.html_preview", language: language))
                                .font(.system(size: 12, weight: .medium))
                        }
                        .foregroundStyle(palette.primary)
                        .padding(.vertical, 4)
                    }
                    .buttonStyle(.plain)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}
