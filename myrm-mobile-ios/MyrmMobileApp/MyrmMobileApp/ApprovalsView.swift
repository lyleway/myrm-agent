// [INPUT] `AppModel` pending approval batches, scene phase and edited-field flows.
// [OUTPUT] `ApprovalsView` batch cards with risk badges, deny/approve and edit-then-approve sheet.
// [POS] Approvals surface; every item is shown, approval controls require an active unlocked scene and never auto-approve.

import SwiftUI
import MyrmMobileKit

struct ApprovalsView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.scenePhase) private var scenePhase
    @State private var editingItem: ApprovalItemView?

    var body: some View {
        NavigationStack {
            List {
                if model.currentSession == nil {
                    Section {
                        Text("Pair a host from Settings to receive approval requests.")
                            .foregroundStyle(.secondary)
                    }
                } else if model.activeChatID == nil && model.pendingApprovals.isEmpty {
                    Section {
                        Text("Open a chat from the Hub to receive its approval cards.")
                            .foregroundStyle(.secondary)
                    }
                }

                if model.desktopOnlyApprovals > 0 {
                    Section {
                        Text("\(model.desktopOnlyApprovals) more approval(s) for this chat require the desktop.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }

                if scenePhase != .active {
                    Section {
                        Text("Approvals require an unlocked, active app. Decisions are disabled while inactive.")
                            .font(.footnote)
                            .foregroundStyle(.orange)
                    }
                }

                if !model.externalApprovals.isEmpty {
                    Section("External agent permissions") {
                        ForEach(model.externalApprovals) { record in
                            ExternalApprovalCard(
                                record: record,
                                disabled: scenePhase != .active || model.isBusy,
                                onApprove: {
                                    Task { _ = await model.resolveExternalApproval(record, decision: .approve) }
                                },
                                onDeny: {
                                    Task { _ = await model.resolveExternalApproval(record, decision: .deny) }
                                }
                            )
                        }
                    }
                }

                ForEach(model.pendingApprovals) { batch in
                    Section {
                        if batch.items.isEmpty {
                            Text("Waiting for items…")
                                .foregroundStyle(.secondary)
                        } else {
                            ForEach(batch.items) { item in
                                ApprovalItemCard(
                                    item: item,
                                    selectedDecision: model.pendingToolDecisions[item.id],
                                    disabled: scenePhase != .active || model.isBusy,
                                    onEdit: { editingItem = item },
                                    onApprove: {
                                        Task { _ = await model.approve(item, chatIDOverride: batch.chatID) }
                                    },
                                    onDeny: {
                                        Task { _ = await model.deny(item, chatIDOverride: batch.chatID) }
                                    }
                                )
                            }
                        }
                    } header: {
                        batchHeader(batch)
                    }
                }
            }
            .navigationTitle("Approvals")
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button("Refresh") {
                        Task { await model.refreshApprovals() }
                    }
                }
            }
            .refreshable {
                await model.refreshApprovals()
            }
            .sheet(item: $editingItem) { item in
                ApprovalEditSheet(
                    item: item,
                    chatIDOverride: chatID(for: item)
                )
                .environmentObject(model)
            }
        }
    }

    private func batchHeader(_ batch: ApprovalBatchView) -> some View {
        HStack {
            Text(batch.isBatch ? "Batch · \(batch.items.count) items" : "Approval request")
            Spacer()
            if let expires = batch.expiresAt {
                Text(Date(timeIntervalSince1970: TimeInterval(expires)).formatted(date: .omitted, time: .shortened))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func chatID(for item: ApprovalItemView) -> String? {
        model.pendingApprovals.first { $0.requestID == item.batchID }?.chatID ?? model.activeChatID
    }
}

private struct ApprovalItemCard: View {
    let item: ApprovalItemView
    let selectedDecision: ToolApprovalDecisionInput?
    let disabled: Bool
    let onEdit: () -> Void
    let onApprove: () -> Void
    let onDeny: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(item.toolName)
                    .font(.headline)
                Spacer()
                if let spend = item.spendSummary {
                    Text(spend)
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.orange)
                }
            }
            if !item.descriptionText.isEmpty {
                Text(item.descriptionText)
                    .font(.subheadline)
            }
            if !item.riskFlags.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(item.riskFlags) { flag in
                            RiskBadge(flag: flag)
                        }
                    }
                }
            }
            if !item.domains.isEmpty {
                Text(item.domains.joined(separator: " · "))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            if !item.fields.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(item.fields) { field in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(field.key)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Text(field.text)
                                .font(.system(.footnote, design: .monospaced))
                                .lineLimit(4)
                        }
                    }
                }
                .padding(8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
            }
            if let selectedDecision {
                Text("Selected: \(decisionLabel(selectedDecision.kind))")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(Color.accentColor)
            }
            HStack(spacing: 10) {
                Button("Deny", role: .destructive, action: onDeny)
                    .buttonStyle(.bordered)
                    .disabled(disabled || !item.allowsDeny)
                Button("Edit & Approve", action: onEdit)
                    .buttonStyle(.bordered)
                    .disabled(disabled || !item.allowsApprove)
                Spacer()
                Button("Approve", action: onApprove)
                    .buttonStyle(.borderedProminent)
                    .disabled(disabled || !item.allowsApprove)
            }
            .font(.footnote)
        }
        .padding(.vertical, 4)
    }

    private func decisionLabel(_ kind: ToolApprovalDecisionInput.Kind) -> String {
        switch kind {
        case .approve:
            return "Approve"
        case .edit:
            return "Edit & Approve"
        case .reject:
            return "Deny"
        }
    }
}

private struct ApprovalEditSheet: View {
    let item: ApprovalItemView
    let chatIDOverride: String?
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var texts: [String: String]
    @State private var errorText: String?

    init(item: ApprovalItemView, chatIDOverride: String?) {
        self.item = item
        self.chatIDOverride = chatIDOverride
        _texts = State(initialValue: Dictionary(
            uniqueKeysWithValues: item.fields.map { ($0.key, $0.text) }
        ))
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Arguments") {
                    ForEach(item.fields) { field in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(field.key)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            if field.isMultiline {
                                TextEditor(text: binding(for: field.key))
                                    .font(.system(.body, design: .monospaced))
                                    .frame(minHeight: 80)
                            } else {
                                TextField(field.key, text: binding(for: field.key))
                                    .font(.system(.body, design: .monospaced))
                                    .textInputAutocapitalization(.never)
                                    .autocorrectionDisabled()
                            }
                        }
                    }
                }
                Section {
                    Text("Only changed fields are sent. Every edited value must keep its original JSON type.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    if let errorText {
                        Text(errorText)
                            .font(.footnote)
                            .foregroundStyle(.red)
                    }
                }
            }
            .navigationTitle("Edit & Approve")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Approve") {
                        Task { await submit() }
                    }
                    .disabled(model.isBusy || scenePhase != .active)
                }
            }
        }
    }

    private func binding(for key: String) -> Binding<String> {
        Binding(
            get: { texts[key] ?? "" },
            set: { texts[key] = $0 }
        )
    }

    private func submit() async {
        let original = Dictionary(uniqueKeysWithValues: item.fields.map { ($0.key, $0.text) })
        var changed: [String: String] = [:]
        for (key, value) in texts where original[key] != value {
            changed[key] = value
        }
        let ok: Bool
        if changed.isEmpty {
            ok = await model.approve(item, chatIDOverride: chatIDOverride)
        } else {
            ok = await model.approveWithEdits(
                item,
                changedTexts: changed,
                chatIDOverride: chatIDOverride
            )
        }
        if ok {
            dismiss()
        } else {
            errorText = model.errorMessage
        }
    }
}
