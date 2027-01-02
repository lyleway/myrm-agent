// [INPUT] External-agent permission `ChatApprovalRecord` and approve/deny callbacks.
// [OUTPUT] `ExternalApprovalCard` showing sanitized permission details with strict decision buttons.
// [POS] Approvals surface card for external-agent permissions; sends only approve/deny to the chat-scoped route.

import SwiftUI
import MyrmMobileKit

struct ExternalApprovalCard: View {
    let record: ChatApprovalRecord
    let disabled: Bool
    let onApprove: () -> Void
    let onDeny: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(record.displayTitle)
                    .font(.headline)
                Spacer()
                if record.severity == "high" {
                    Text("High risk")
                        .font(.caption2.weight(.semibold))
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Color.red.opacity(0.15), in: Capsule())
                        .foregroundStyle(Color.red)
                }
            }
            if let reason = record.reason, !reason.isEmpty, reason != record.displayTitle {
                Text(reason)
                    .font(.subheadline)
            }
            if !record.detailFields.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(record.detailFields) { field in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(field.key)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Text(field.text)
                                .font(.system(.footnote, design: .monospaced))
                                .lineLimit(6)
                        }
                    }
                }
                .padding(8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
            }
            HStack {
                Button("Deny", role: .destructive, action: onDeny)
                    .buttonStyle(.bordered)
                    .disabled(disabled)
                Spacer()
                Button("Approve", action: onApprove)
                    .buttonStyle(.borderedProminent)
                    .disabled(disabled)
            }
            .font(.footnote)
        }
        .padding(.vertical, 4)
    }
}
