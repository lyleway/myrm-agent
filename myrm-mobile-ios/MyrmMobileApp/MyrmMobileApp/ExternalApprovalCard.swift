// [INPUT] External-agent permission `ChatApprovalRecord`, language and approve/deny callbacks.
// [OUTPUT] `ExternalApprovalCard` using brand semantic tokens with strict allow/deny actions.
// [POS] Inline approval card for external permissions; sends only approve/deny to the chat-scoped route.

import MyrmMobileKit
import SwiftUI

struct ExternalApprovalCard: View {
    let record: ChatApprovalRecord
    let language: AppLanguage
    let disabled: Bool
    let onApprove: () -> Void
    let onDeny: () -> Void
    @Environment(\.myrmPalette) private var palette

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(record.displayTitle)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(palette.foreground)
                Spacer()
                Text(
                    record.severity == "high"
                        ? L10n.text("approval.risk_domain", language: language)
                        : L10n.text("approval.external_badge", language: language)
                )
                .font(.caption2.weight(.semibold))
                .padding(.horizontal, 8)
                .padding(.vertical, 3)
                .background((record.severity == "high" ? palette.destructive : palette.warning).opacity(0.14), in: Capsule())
                .foregroundStyle(record.severity == "high" ? palette.destructiveText : palette.warning)
            }
            if let reason = record.reason, !reason.isEmpty, reason != record.displayTitle {
                Text(reason)
                    .font(.system(size: 13))
                    .foregroundStyle(palette.foreground)
            }
            if !record.detailFields.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(record.detailFields) { field in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(field.key)
                                .font(.caption2)
                                .foregroundStyle(palette.mutedForeground)
                            Text(field.text)
                                .font(.system(size: 12, design: .monospaced))
                                .foregroundStyle(palette.foreground)
                                .lineLimit(5)
                        }
                    }
                }
                .padding(8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(palette.codeBg, in: RoundedRectangle(cornerRadius: MyrmRadii.sm, style: .continuous))
            }
            HStack(spacing: 8) {
                Button(action: onDeny) {
                    Text(L10n.text("approval.reject", language: language))
                        .font(.system(size: 13, weight: .medium))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 8)
                        .foregroundStyle(palette.destructiveText)
                        .background(palette.card)
                        .overlay(
                            RoundedRectangle(cornerRadius: MyrmRadii.sm, style: .continuous)
                                .stroke(palette.border, lineWidth: 1)
                        )
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.sm, style: .continuous))
                }
                .disabled(disabled)

                Button(action: onApprove) {
                    Text(L10n.text("approval.approve", language: language))
                        .font(.system(size: 13, weight: .semibold))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 8)
                        .foregroundStyle(palette.accentWarmForeground)
                        .background(palette.accentWarm)
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.sm, style: .continuous))
                }
                .disabled(disabled)
            }
        }
        .padding(12)
        .background(palette.secondary)
        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous)
                .stroke(palette.border, lineWidth: 1)
        )
    }
}
