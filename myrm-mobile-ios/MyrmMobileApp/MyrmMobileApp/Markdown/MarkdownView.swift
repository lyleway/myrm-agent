// [INPUT] Markdown string from assistant messages or streaming chunks.
// [OUTPUT] Editorial SwiftUI markdown rendering with inline styling, scrollable tables and copyable code blocks.
// [POS] Native streaming-safe markdown view; avoids WebView for ordinary prose responses.

import MyrmMobileKit
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

struct MarkdownView: View {
    let text: String
    let language: AppLanguage
    @Environment(\.myrmPalette) private var palette

    var body: some View {
        let blocks = MarkdownParser.parse(text)
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                render(block)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func render(_ block: MarkdownBlock) -> some View {
        switch block {
        case .heading(let level, let content):
            inlineText(content)
                .font(headingFont(level))
                .foregroundStyle(palette.foreground)
                .textSelection(.enabled)
        case .paragraph(let content):
            inlineText(content)
                .font(.system(size: 15))
                .lineSpacing(4)
                .foregroundStyle(palette.foreground)
                .textSelection(.enabled)
        case .codeBlock(let lang, let code, _):
            CodeBlockCardView(languageLabel: lang, code: code, appLanguage: language)
        case .quote(let content):
            HStack(alignment: .top, spacing: 10) {
                RoundedRectangle(cornerRadius: 2)
                    .fill(palette.primary)
                    .frame(width: 3)
                inlineText(content)
                    .font(.system(size: 14))
                    .lineSpacing(3)
                    .foregroundStyle(palette.mutedForeground)
                    .textSelection(.enabled)
            }
        case .list(let items):
            VStack(alignment: .leading, spacing: 5) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    HStack(alignment: .top, spacing: 8) {
                        Text(item.marker)
                            .font(.system(size: 14, weight: .medium))
                            .foregroundStyle(palette.primary)
                        inlineText(item.text)
                            .font(.system(size: 15))
                            .lineSpacing(3)
                            .foregroundStyle(palette.foreground)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
        case .table(let headers, let rows):
            MarkdownTableView(headers: headers, rows: rows)
        case .rule:
            Rectangle()
                .fill(palette.border)
                .frame(height: 1)
        }
    }

    private func headingFont(_ level: Int) -> Font {
        switch level {
        case 1: return .system(size: 20, weight: .semibold)
        case 2: return .system(size: 18, weight: .semibold)
        case 3: return .system(size: 16, weight: .semibold)
        default: return .system(size: 15, weight: .medium)
        }
    }

    private func inlineText(_ raw: String) -> Text {
        let options = AttributedString.MarkdownParsingOptions(
            interpretedSyntax: .inlineOnlyPreservingWhitespace
        )
        if var attributed = try? AttributedString(markdown: raw, options: options) {
            for run in attributed.runs {
                if run.inlinePresentationIntent?.contains(.code) == true {
                    attributed[run.range].font = .system(size: 13, design: .monospaced)
                    attributed[run.range].foregroundColor = palette.primaryDark
                    attributed[run.range].backgroundColor = palette.codeBg
                } else if run.link != nil {
                    attributed[run.range].foregroundColor = palette.primary
                }
            }
            return Text(attributed)
        }
        return Text(raw)
    }
}

private struct CodeBlockCardView: View {
    let languageLabel: String
    let code: String
    let appLanguage: AppLanguage
    @Environment(\.myrmPalette) private var palette
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(languageLabel.isEmpty ? L10n.text("chat.code_block", language: appLanguage) : languageLabel)
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundStyle(palette.mutedForeground)
                Spacer()
                Button {
                    #if canImport(UIKit)
                    UIPasteboard.general.string = code
                    #endif
                    copied = true
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
                        copied = false
                    }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: copied ? "checkmark" : "doc.on.doc")
                            .font(.system(size: 11, weight: .medium))
                        Text(L10n.text(copied ? "common.copied" : "common.copy", language: appLanguage))
                            .font(.system(size: 12, weight: .medium))
                    }
                    .foregroundStyle(copied ? palette.primary : palette.mutedForeground)
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(palette.secondary)

            ScrollView(.horizontal, showsIndicators: false) {
                Text(code)
                    .font(.system(size: 13, design: .monospaced))
                    .foregroundStyle(palette.foreground)
                    .textSelection(.enabled)
                    .padding(12)
            }
        }
        .background(palette.codeBg)
        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous)
                .stroke(palette.codeBorder, lineWidth: 1)
        )
    }
}

private struct MarkdownTableView: View {
    let headers: [String]
    let rows: [[String]]
    @Environment(\.myrmPalette) private var palette

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 0) {
                if !headers.isEmpty {
                    tableRow(headers, isHeader: true, alternate: false)
                    Rectangle().fill(palette.border).frame(height: 1)
                }
                ForEach(Array(rows.enumerated()), id: \.offset) { idx, row in
                    tableRow(row, isHeader: false, alternate: idx % 2 == 1)
                    if idx < rows.count - 1 {
                        Rectangle().fill(palette.border).frame(height: 1)
                    }
                }
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous)
                .stroke(palette.border, lineWidth: 1)
        )
    }

    private func tableRow(_ cells: [String], isHeader: Bool, alternate: Bool) -> some View {
        HStack(spacing: 0) {
            ForEach(Array(cells.enumerated()), id: \.offset) { _, cell in
                Text(cell)
                    .font(.system(size: 13, weight: isHeader ? .semibold : .regular))
                    .foregroundStyle(palette.foreground)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .frame(minWidth: 96, maxWidth: 220, alignment: .leading)
            }
        }
        .background(isHeader ? palette.secondary : (alternate ? palette.codeBg : palette.card))
    }
}
