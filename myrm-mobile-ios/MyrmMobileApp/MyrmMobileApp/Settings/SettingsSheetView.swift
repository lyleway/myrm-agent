// [INPUT] `AppModel` host roster, appearance/language preferences and scanner callback.
// [OUTPUT] Clean ToC settings sheet with scan CTA, device switcher, appearance/language toggles and About section.
// [POS] Settings sheet; keeps engineering diagnostics tucked into `ConnectionDiagnosticsView`.

import SwiftUI

struct SettingsSheetView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.myrmPalette) private var palette
    let onOpenScanner: () -> Void
    @State private var confirmDisconnect = false

    private var appVersion: String {
        let short = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0.1.0"
        let build = Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "1"
        return "\(short) (\(build))"
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    Button(action: onOpenScanner) {
                        HStack(spacing: 8) {
                            Image(systemName: "qrcode.viewfinder")
                                .font(.system(size: 17, weight: .medium))
                            Text(model.localized("settings.scan_add"))
                                .font(.system(size: 14, weight: .semibold))
                        }
                        .frame(maxWidth: .infinity)
                        .frame(height: 48)
                        .background(palette.accentWarm)
                        .foregroundStyle(palette.accentWarmForeground)
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.md, style: .continuous))
                    }
                    .buttonStyle(.plain)

                    sectionCard(title: "settings.devices") {
                        ForEach(model.hosts, id: \.profileID) { host in
                            let isActive = host.profileID == model.activeHostID
                            Button {
                                model.switchHost(host.profileID)
                            } label: {
                                HStack(spacing: 10) {
                                    Circle()
                                        .fill(isActive ? palette.primary : palette.border)
                                        .frame(width: 8, height: 8)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(host.displayName)
                                            .font(.system(size: 14, weight: isActive ? .semibold : .regular))
                                            .foregroundStyle(palette.foreground)
                                        Text(model.localized(isActive ? "settings.device_connected" : "settings.device_disconnected"))
                                            .font(.system(size: 12))
                                            .foregroundStyle(palette.mutedForeground)
                                    }
                                    Spacer()
                                    if isActive {
                                        Image(systemName: "checkmark")
                                            .font(.system(size: 13, weight: .semibold))
                                            .foregroundStyle(palette.primary)
                                    }
                                }
                                .padding(.vertical, 6)
                            }
                            .buttonStyle(.plain)
                        }
                    }

                    sectionCard(title: "settings.appearance") {
                        HStack(spacing: 8) {
                            segment(model.localized("settings.theme_system"), selected: model.themeMode == .system) {
                                model.setThemeMode(.system)
                            }
                            segment(model.localized("settings.theme_light"), selected: model.themeMode == .light) {
                                model.setThemeMode(.light)
                            }
                            segment(model.localized("settings.theme_dark"), selected: model.themeMode == .dark) {
                                model.setThemeMode(.dark)
                            }
                        }
                    }

                    sectionCard(title: "settings.language") {
                        HStack(spacing: 8) {
                            segment(model.localized("settings.lang_system"), selected: model.language == .system) {
                                model.setLanguage(.system)
                            }
                            segment(model.localized("settings.lang_zh"), selected: model.language == .zh) {
                                model.setLanguage(.zh)
                            }
                            segment(model.localized("settings.lang_en"), selected: model.language == .en) {
                                model.setLanguage(.en)
                            }
                        }
                    }

                    NavigationLink {
                        ConnectionDiagnosticsView()
                    } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(model.localized("settings.diagnostics"))
                                    .font(.system(size: 14, weight: .medium))
                                    .foregroundStyle(palette.foreground)
                                Text(model.localized("settings.diagnostics_subtitle"))
                                    .font(.system(size: 12))
                                    .foregroundStyle(palette.mutedForeground)
                            }
                            Spacer()
                            Image(systemName: "chevron.right")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(palette.mutedForeground)
                        }
                        .padding(14)
                        .background(palette.card)
                        .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                                .stroke(palette.border, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)

                    sectionCard(title: "settings.about") {
                        Text("\(model.localized("settings.version")) \(appVersion)")
                            .font(.system(size: 13))
                            .foregroundStyle(palette.foreground)
                        Text(model.localized("settings.control_plane_note"))
                            .font(.system(size: 12))
                            .foregroundStyle(palette.mutedForeground)
                        Text(model.localized("settings.privacy_note"))
                            .font(.system(size: 12))
                            .foregroundStyle(palette.mutedForeground)
                    }

                    if model.activeHostID != nil {
                        Button(model.localized("settings.disconnect"), role: .destructive) {
                            confirmDisconnect = true
                        }
                        .font(.system(size: 13))
                        .foregroundStyle(palette.destructiveText)
                        .frame(maxWidth: .infinity)
                        .padding(.top, 4)
                    }
                }
                .padding(20)
            }
            .background(palette.background)
            .navigationTitle(model.localized("settings.title"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.localized("common.done")) { dismiss() }
                }
            }
            .confirmationDialog(
                model.localized("settings.disconnect_confirm_title"),
                isPresented: $confirmDisconnect,
                titleVisibility: .visible
            ) {
                Button(model.localized("settings.disconnect"), role: .destructive) {
                    if let id = model.activeHostID {
                        model.revokeHost(id)
                        dismiss()
                    }
                }
                Button(model.localized("common.cancel"), role: .cancel) {}
            } message: {
                Text(model.localized("settings.disconnect_confirm_body"))
            }
        }
    }

    private func sectionCard<Content: View>(title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(model.localized(title))
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(palette.mutedForeground)
            VStack(alignment: .leading, spacing: 8, content: content)
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(palette.card)
                .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: MyrmRadii.lg, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )
        }
    }

    private func segment(_ label: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(label)
                .font(.system(size: 12, weight: selected ? .semibold : .regular))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
                .foregroundStyle(selected ? palette.primaryForeground : palette.foreground)
                .background(selected ? palette.primary : palette.secondary)
                .clipShape(RoundedRectangle(cornerRadius: MyrmRadii.sm, style: .continuous))
        }
        .buttonStyle(.plain)
    }
}
