// [INPUT] `AppModel`, horizontal size class and sheet/drawer presentation states.
// [OUTPUT] Chat-first shell with onboarding gate, 24pt left-edge swipe drawer (85% width) and iPad split column.
// [POS] Top-level iOS shell replacing the obsolete 5-Tab `RootView`.

import SwiftUI

struct RootShellView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.myrmPalette) private var palette

    @State private var drawerOpen = false
    @State private var showSettings = false
    @State private var showSchedules = false
    @State private var showScanner = false

    var body: some View {
        Group {
            if model.activeHost == nil {
                OnboardingView {
                    showScanner = true
                }
            } else if sizeClass == .regular {
                HStack(spacing: 0) {
                    SidebarDrawerView(
                        onSelectChat: { chatID in
                            Task { await model.openExistingChat(chatID) }
                        },
                        onNewChat: { model.startNewChat() },
                        onOpenPending: {},
                        onOpenSchedules: openSchedules,
                        onOpenSettings: { showSettings = true }
                    )
                    .frame(width: 300)
                    Rectangle().fill(palette.border).frame(width: 1)
                    ChatCanvasView(showsMenuButton: false, onOpenDrawer: {})
                }
            } else {
                phoneDrawerShell
            }
        }
        .task {
            model.bootstrap()
        }
        .sheet(isPresented: $showSettings) {
            SettingsSheetView(onOpenScanner: {
                showSettings = false
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                    showScanner = true
                }
            })
        }
        .sheet(isPresented: $showSchedules) {
            SchedulesSheetView()
        }
        .sheet(isPresented: $showScanner) {
            QRScannerSheet { scanned in
                Task { await model.pairScannedLink(scanned) }
            }
        }
        .sheet(
            item: $model.pendingPairingPreview,
            onDismiss: { model.cancelPendingPairing() }
        ) { preview in
            PairingConfirmationView(
                preview: preview,
                language: model.language,
                isBusy: model.isBusy,
                onConfirm: { Task { await model.confirmPendingPairing() } },
                onCancel: { model.cancelPendingPairing() }
            )
        }
    }

    private var phoneDrawerShell: some View {
        GeometryReader { proxy in
            let drawerWidth = min(proxy.size.width * 0.85, 340)
            ZStack(alignment: .leading) {
                ChatCanvasView(showsMenuButton: true) {
                    Task { await model.loadHub() }
                    withAnimation(.spring(response: 0.28, dampingFraction: 0.88)) {
                        drawerOpen = true
                    }
                }
                .overlay(alignment: .leading) {
                    // 24pt left-edge drag hit zone avoids hijacking horizontal code-block scrolling.
                    if !drawerOpen {
                        Color.clear
                            .frame(width: 24)
                            .contentShape(Rectangle())
                            .gesture(
                                DragGesture(minimumDistance: 12)
                                    .onEnded { value in
                                        if value.translation.width > 56 {
                                            Task { await model.loadHub() }
                                            withAnimation(.spring(response: 0.28, dampingFraction: 0.88)) {
                                                drawerOpen = true
                                            }
                                        }
                                    }
                            )
                    }
                }

                if drawerOpen {
                    palette.foreground.opacity(0.28)
                        .ignoresSafeArea()
                        .onTapGesture {
                            withAnimation(.easeOut(duration: 0.2)) {
                                drawerOpen = false
                            }
                        }

                    SidebarDrawerView(
                        onSelectChat: { chatID in
                            closeDrawer()
                            Task { await model.openExistingChat(chatID) }
                        },
                        onNewChat: {
                            closeDrawer()
                            model.startNewChat()
                        },
                        onOpenPending: {
                            closeDrawer()
                        },
                        onOpenSchedules: {
                            closeDrawer()
                            openSchedules()
                        },
                        onOpenSettings: {
                            closeDrawer()
                            showSettings = true
                        }
                    )
                    .frame(width: drawerWidth)
                    .transition(.move(edge: .leading))
                    .gesture(
                        DragGesture(minimumDistance: 16)
                            .onEnded { value in
                                if value.translation.width < -56 {
                                    closeDrawer()
                                }
                            }
                    )
                }
            }
        }
    }

    private func closeDrawer() {
        withAnimation(.easeOut(duration: 0.2)) {
            drawerOpen = false
        }
    }

    private func openSchedules() {
        showSchedules = true
        Task { await model.loadTasksAndCron() }
    }
}
