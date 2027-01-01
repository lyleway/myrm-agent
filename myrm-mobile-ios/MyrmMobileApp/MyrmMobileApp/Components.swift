// [INPUT] `AppModel` error/info strings and approval risk flags.
// [OUTPUT] `StatusBanner`, `RiskBadge` and small reusable SwiftUI components.
// [POS] Shared presentation components; never renders tokens or raw pairing links.

import SwiftUI
import MyrmMobileKit

struct StatusBanner: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        if let error = model.errorMessage {
            banner(text: error, systemImage: "exclamationmark.triangle.fill", tint: .red)
        } else if let info = model.infoMessage {
            banner(text: info, systemImage: "info.circle.fill", tint: .accentColor)
        }
    }

    private func banner(text: String, systemImage: String, tint: Color) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: systemImage)
                .foregroundStyle(tint)
            Text(text)
                .font(.footnote)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button {
                model.clearMessages()
            } label: {
                Image(systemName: "xmark")
                    .font(.caption)
            }
            .accessibilityLabel("Dismiss message")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(.thinMaterial)
    }
}

struct RiskBadge: View {
    let flag: ApprovalRiskFlag

    var body: some View {
        Text(flag.label)
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(tint.opacity(0.15), in: Capsule())
            .foregroundStyle(tint)
    }

    private var tint: Color {
        switch flag {
        case .irreversibleDestructive, .requiresDualInsurance, .smartDenied:
            return .red
        case .spend, .sociallyIrreversible, .heldForPerson:
            return .orange
        case .domainApproval:
            return .blue
        }
    }
}

struct HostRequiredView: View {
    let title: String
    let message: String

    var body: some View {
        ContentUnavailableView {
            Label(title, systemImage: "link.badge.plus")
        } description: {
            Text(message)
        }
    }
}
