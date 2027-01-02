// [INPUT] `AppModel` pending tool batches, external approvals, receipts and `@Environment(\.scenePhase)`.
// [OUTPUT] Slide-above-composer inline approval sheet gated strictly by `scenePhase == .active`.
// [POS] Replaces the separate Approvals tab; preserves active-foreground gate and `WORKBENCH R12` receipts.

import MyrmMobileKit
import SwiftUI

struct InlineApprovalSheet: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.myrmPalette) private var palette
    @State private var editingItem: ApprovalItemView?

    private var hasPending: Bool {
        !model.pendingApprovals.isEmpty || !model.externalApprovals.isEmpty
    }

    private var gateDisabled: Bool {
        scenePhase != .active || model.isBusy
    }

    var body: some View {
        if hasPending || !model.approvalReceipts.isEmpty {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if hasPending {
                        HStack(spacing: 6) {
                            Image(systemName: "checkmark.shield")
                                .font(.system(size: 14, weight: .medium))
                                .foregroundStyle(palette.accentWarm)
                            Text(model.localized("approval.title"))
                                .font(.system(size: 14, weight: .semibold))
                                .foregroundStyle(palette.foreground)
                        }
                        if scenePhase != .active {
                            Text(model.localized("approval.foreground_hint"))
                                .font(.system(size: 12))
                                .foregroundStyle(palette.warning)
                        }
                    }

                    ForEach(model.externalApprovals) { record in
                        ExternalApprovalCard(
                            record: record,
                            language: model.language,
                            disabled: gateDisabled,
                            onApprove: {
                                Task { _ = await model.resolveExternalApproval(record, decision: .approve) }
                            },
                            onDeny: {
                                Task { _ = await model.resolveExternalApproval(record, decision: .deny) }
                            }
                        )
                    }

                    ForEach(model.pendingApprovals) { batch in
                        VStack(alignment: .leading, spacing: 8) {
                            ForEach(batch.items) { item in
                                toolItemCard(item)
                            }
                        }
                    }

                    if !hasPending, let latest = model.approvalReceipts.first {
                        receiptRow(latest)
                    }
                }
                .padding(14)
            }
            .task(id: hasPending ? "pending" : (model.approvalReceipts.first?.id ?? "")) {
                guard !hasPending, !model.approvalReceipts.isEmpty else { return }
                try? await Task.sleep(nanoseconds: 5_000_000_000)
                if !Task.isCancelled && !hasPending {
                    model.dismissReceipts()
                }
            }
            .frame(maxHeight: 300)
            .background(palette.card)
            .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                    .stroke(hasPending ? palette.accentWarm.opacity(0.5) : palette.border, lineWidth: 1)
            )
            .padding(.horizontal, 14)
            .sheet(item: $editingItem) { item in
                InlineApprovalEditSheet(item: item, disabled: gateDisabled) { changed in
                    editingItem = nil
                    Task { _ = await model.approveWithEdits(item, changedTexts: changed) }
                }
            }
        }
    }

    private func toolItemCard(_ item: ApprovalItemView) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(item.descriptionText.isEmpty ? item.toolName : item.descriptionText)
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(palette.foreground)
            if !item.riskFlags.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(item.riskFlags) { flag in
                            let severe = flag == .heldForPerson || flag == .irreversibleDestructive || flag == .sociallyIrreversible || flag == .smartDenied
                            Text(model.localized(riskKey(flag)))
                                .font(.system(size: 11, weight: .medium))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background((severe ? palette.destructive : palette.warning).opacity(0.14), in: RoundedRectangle(cornerRadius: MyrmRadii.sm))
                                .foregroundStyle(severe ? palette.destructiveText : palette.warning)
                        }
                    }
                }
            }
            HStack(spacing: 8) {
                if item.allowsDeny {
                    actionChip("approval.reject", tint: palette.destructiveText) {
                        Task { _ = await model.deny(item) }
                    }
                }
                if !item.fields.isEmpty {
                    actionChip("approval.edit_approve", tint: palette.foreground) {
                        editingItem = item
                    }
                }
                if item.allowsApprove {
                    actionChip("approval.approve", tint: palette.primary, filled: true) {
                        Task { _ = await model.approve(item) }
                    }
                }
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

    private func actionChip(_ key: String, tint: Color, filled: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(model.localized(key))
                .font(.system(size: 12, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 7)
                .foregroundStyle(filled ? palette.primaryForeground : tint)
                .background(filled ? palette.primary : palette.card)
                .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: MyrmRadii.sm, style: .continuous)
                        .stroke(filled ? palette.primary : palette.border, lineWidth: 1)
                )
        }
        .disabled(gateDisabled)
    }

    private func receiptRow(_ receipt: ApprovalReceipt) -> some View {
        let key: String
        let tint: Color
        switch receipt.status {
        case .confirmed:
            key = "approval.state_confirmed"
            tint = palette.primary
        case .handledOnDesktop:
            key = "approval.state_handled_desktop"
            tint = palette.mutedForeground
        case .pendingCheck:
            key = "approval.state_pending_check"
            tint = palette.warning
        }
        return HStack(spacing: 8) {
            Text(receipt.label)
                .font(.system(size: 12))
                .foregroundStyle(palette.mutedForeground)
            Spacer()
            Text(model.localized(key))
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(tint)
            Button {
                model.dismissReceipts()
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(palette.mutedForeground)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(model.localized("common.close"))
        }
    }

    private func riskKey(_ flag: ApprovalRiskFlag) -> String {
        switch flag {
        case .heldForPerson: return "approval.risk_person"
        case .spend: return "approval.risk_spend"
        case .irreversibleDestructive: return "approval.risk_irreversible"
        case .sociallyIrreversible: return "approval.risk_social"
        case .requiresDualInsurance: return "approval.risk_dual"
        case .domainApproval: return "approval.risk_domain"
        case .smartDenied: return "approval.risk_denied"
        }
    }
}

private struct InlineApprovalEditSheet: View {
    let item: ApprovalItemView
    let disabled: Bool
    let onSubmit: ([String: String]) -> Void
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.myrmPalette) private var palette
    @State private var draftTexts: [String: String] = [:]

    var body: some View {
        NavigationStack {
            Form {
                ForEach(item.fields) { field in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(field.key)
                            .font(.caption)
                            .foregroundStyle(palette.mutedForeground)
                        TextField(
                            field.key,
                            text: Binding(
                                get: { draftTexts[field.key] ?? field.text },
                                set: { draftTexts[field.key] = $0 }
                            ),
                            axis: field.isMultiline ? .vertical : .horizontal
                        )
                        .font(.system(size: 13, design: .monospaced))
                    }
                }
            }
            .navigationTitle(model.localized("approval.edit_approve"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.localized("common.cancel")) { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(model.localized("approval.submit")) {
                        var changed: [String: String] = [:]
                        for field in item.fields {
                            let current = draftTexts[field.key] ?? field.text
                            if current != field.text {
                                changed[field.key] = current
                            }
                        }
                        onSubmit(changed)
                    }
                    .disabled(disabled)
                }
            }
            .onAppear {
                draftTexts = Dictionary(uniqueKeysWithValues: item.fields.map { ($0.key, $0.text) })
            }
        }
    }
}
