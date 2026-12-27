// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UIKit
import UserNotifications

@main
struct GuDuuApp: App {
    @UIApplicationDelegateAdaptor(PhoneAppDelegate.self) private var appDelegate
    init() { AuthCopy.registerDeviceLanguage() }
    var body: some Scene {
        WindowGroup {
            SingleMainWindow {
            Group {
            #if DEBUG
            if ProcessInfo.processInfo.arguments.contains("--preview-files") {
                FilePreviewAcceptance()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-faces") {
                GuDuuFaceGallery()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-loading") {
                TerminalLoadingPreview()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-daily-entry") {
                HomeSettingsView(model: nil, initialPage: "Settings")
            } else if ProcessInfo.processInfo.arguments.contains("--preview-apple-extension") {
                AppleSubscriptionView(store: AppleSubscriptions.extensionAcceptancePreview(), language: "zh-Hant")
            } else if ProcessInfo.processInfo.arguments.contains("--preview-balances") {
                HomeMembershipView(model: nil, language: "zh-Hant", previewUsage: .object([
                    "plan": .object(["limit": .number(30000), "available": .number(25000), "used": .number(4000), "held": .number(1000)]),
                    "purchased": .object(["limit": .number(10000), "available": .number(9000), "used": .number(800), "held": .number(200)]),
                    "manual_gift": .object(["limit": .number(500), "available": .number(400), "used": .number(100), "held": .number(0)]),
                    "free": .object(["limit": .number(100), "available": .number(90), "used": .number(5), "held": .number(5)]),
                    "daily_claim": .object(["claims_enabled": .bool(false), "reason": .string("unavailable"), "rules": .object(["daily_claim": .number(ProcessInfo.processInfo.arguments.contains("--preview-updated-rules") ? 30 : 40), "balance_cap": .number(ProcessInfo.processInfo.arguments.contains("--preview-updated-rules") ? 120 : 100)])])
                ]))
            } else if ProcessInfo.processInfo.arguments.contains("--preview-chat-cards") {
                ChatCardsPreview().overlay {
                    if ProcessInfo.processInfo.arguments.contains("--offline-notice") {
                        ConnectionNotice(server: "192.168.1.20", busy: false, onClose: {}, onSwitch: {}) {}
                            .padding(.horizontal, 16).padding(.top, 88).frame(maxHeight: .infinity, alignment: .top)
                    }
                    if let index = ProcessInfo.processInfo.arguments.firstIndex(of: "--voice-hold") {
                        VoiceHoldPreview(action: ProcessInfo.processInfo.arguments.dropFirst(index + 1).first ?? "")
                    }
                }
            } else if ProcessInfo.processInfo.arguments.contains("--preview-own-server") {
                OwnServerSignInPreview()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-recovery") {
                // --own shows a removed self-hosted server; without it, GuDuu's own service.
                TerminalLoginView(onContinue: { _ in }, recovery: SignInRecovery(
                    server: ProcessInfo.processInfo.arguments.contains("--own") ? "192.168.1.20" : nil,
                    errorKey: "auth.error.network", busy: false) {})
            } else if ProcessInfo.processInfo.arguments.contains("--preview-mcp") {
                MCPServersPreview()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-connectors") {
                HomeSettingsView(model: nil, initialPage: ProcessInfo.processInfo.arguments.contains("--skills") ? "Skills" : "Connectors")
            } else if ProcessInfo.processInfo.arguments.contains("--preview-ai-data") {
                AIDataNoticeView(language: AuthCopy.language, agree: { false })
            } else if ProcessInfo.processInfo.arguments.contains("--preview-goal-reminders") {
                GoalReminderPreview()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-permissions") {
                PhonePermissionIntroduction()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-social") {
                HomeSocialPreview()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-task-status") {
                TaskStatusPreviewScreen()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-auth-steps") {
                TerminalAuthGallery()
            } else if ProcessInfo.processInfo.arguments.contains("--ocean") {
                OceanTerminalPreview()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-sage-login") {
                SageLoginPreview(isDark: ProcessInfo.processInfo.arguments.contains("--sage-dark"), isOcean: ProcessInfo.processInfo.arguments.contains("--ocean"))
            } else if ProcessInfo.processInfo.arguments.contains("--preview-terminal-login") {
                TerminalLoginView(providers: ProcessInfo.processInfo.arguments.contains("--apple") ? [.google, .apple] : [.google])
            } else if ProcessInfo.processInfo.arguments.contains("--preview-dawn-reader") {
                ScrollView {
                    VStack(alignment: .leading, spacing: Dawn.sectionGap) {
                        ConversationMessage(value: "Can you help me plan a quiet weekend?", own: true,
                                            label: "", language: "en", richText: false)
                        ConversationMessage(value: "Start with one place you can reach on foot. Leave your phone in your pocket for the first ten minutes.\n\n> A little space in the day is worth keeping.\n\n# Saturday morning\n\n- Walk to the library.\n- Choose a book from the returns shelf.",
                                            own: false, label: "GuDuu", language: "en", richText: true)
                    }.padding(Dawn.readingMargin)
                }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).modifier(AuthAppearance())
            } else if ProcessInfo.processInfo.arguments.contains("--preview-reply") {
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        ConversationMessage(value: "查看下有什麼新郵件", own: true, label: "", language: "zh-Hans", richText: false)
                        ConversationMessage(value: """
                        早上好！下面有幾件事，建議你先看一下，再開始今天的工作。

                        - **項目更新已經通過**
                          [查看示例更新](https://example.org/updates/1) 在凌晨完成，**測試全部通過**，可以安排發佈。
                        - **存儲空間快滿了：**建議先清理舊備份，再看**「套餐」**是否夠用。
                          - 舊備份約 12 GB
                          - 說明見 https://example.org/storage，可以直接打開
                        - 配置項 `auto_clean` 目前沒有打開。

                        ## 接下來

                        1. 打開更新說明，確認這次的改動範圍沒有遺漏
                        2. 發佈前再檢查一次

                        > 沒有收到新的付款提醒。

                        | 郵件 | 處理 |
                        |---|---|
                        | 項目更新 | **今天** |
                        | 存儲提醒 | 本周 |
                        """, own: false, label: "GuDuu", language: "zh-Hans", richText: true)
                        ConversationMessage(value: "好的，已經記下了。", own: false, label: "GuDuu", language: "zh-Hans", richText: true)
                    }.padding(.horizontal, Duet.conversationMargin)
                }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).modifier(AuthAppearance())
            } else if ProcessInfo.processInfo.arguments.contains("--preview-launch") {
                GuDuuLaunchView().modifier(AuthAppearance())
            } else if ProcessInfo.processInfo.arguments.contains("--preview-private-chat") {
                PrivateChatLayoutPreview()
            } else if ProcessInfo.processInfo.arguments.contains("--preview-onboarding") {
                OnboardingFlow().modifier(AuthAppearance())
            } else if ProcessInfo.processInfo.arguments.contains("--preview-home") {
                HomePreviewView()
            } else {
                AuthenticationRootView().id(ServerChoice.shared.revision)
            }
            #else
            AuthenticationRootView().id(ServerChoice.shared.revision)
            #endif
            }.background(KeyboardDismissInstaller())
                .guduuControlStyles()
                .onOpenURL { url in
                    SystemAuthentication.receiveXCallback(url)
                }
            }
        }
        .commands { CommandGroup(replacing: .newItem) {} }
        // The Mac terminal opens in its own movable window (see TerminalWindowHub).
        WindowGroup(id: TerminalWindowHub.sceneID, for: String.self) { _ in
            TerminalWindowRoot().guduuControlStyles()
        }
    }
}

/// UIKit controllers presented by the app obey the same phone orientation policy.
final class PhoneAppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UIRefreshControl.appearance().tintColor = .clear // Shared four-bar refresh indicator replaces the system spinner.
        UNUserNotificationCenter.current().delegate = self
        return true
    }
    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) { PhoneNotifications.shared.received(deviceToken) }
    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) { PhoneNotifications.shared.failed() }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse, withCompletionHandler completionHandler: @escaping () -> Void) {
        let info = response.notification.request.content.userInfo
        let owner = info["guduu_owner"] as? String ?? ""
        let room = info["room_id"] as? String ?? ""
        Task { @MainActor in PhoneNotifications.shared.receiveTap(owner:owner,room:room) }
        completionHandler()
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        let owner = notification.request.content.userInfo["guduu_owner"] as? String ?? ""
        let room = notification.request.content.userInfo["room_id"] as? String ?? ""
        return await MainActor.run { PhoneNotifications.shared.shouldPresent(owner:owner,room:room) ? [.banner,.sound] : [] }
    }
    func application(_ application: UIApplication, supportedInterfaceOrientationsFor window: UIWindow?) -> UIInterfaceOrientationMask {
        UIDevice.current.userInterfaceIdiom == .phone ? .portrait : .all
    }
}

/// A non-cancelling window gesture also covers sheets and full-screen presentations.
private struct KeyboardDismissInstaller: UIViewRepresentable {
    func makeUIView(context: Context) -> KeyboardDismissView { KeyboardDismissView() }
    func updateUIView(_ uiView: KeyboardDismissView, context: Context) {}
}
private final class KeyboardDismissView: UIView, UIGestureRecognizerDelegate {
    private weak var installedWindow: UIWindow?
    private lazy var tap = UITapGestureRecognizer(target: self, action: #selector(dismissKeyboard))
    override func didMoveToWindow() {
        super.didMoveToWindow()
        guard installedWindow !== window else { return }
        installedWindow?.removeGestureRecognizer(tap)
        installedWindow = window
        #if targetEnvironment(macCatalyst)
        // Keep the shared tablet layout usable when resizing a desktop window.
        window?.windowScene?.sizeRestrictions?.minimumSize = CGSize(width: 800, height: 600)
        #endif
        tap.cancelsTouchesInView = false
        tap.delegate = self
        window?.addGestureRecognizer(tap)
    }
    @objc private func dismissKeyboard() { installedWindow?.endEditing(true) }
    func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
        var view = touch.view
        while let current = view, current !== installedWindow {
            // Editing, selection, links, and actual buttons retain their normal gestures.
            if current is UIControl || current is UITextView || current is UITextField { return false }
            view = current.superview
        }
        return true
    }
    func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer) -> Bool { true }
}

#if DEBUG
// Standalone design review only. No account, task executor, or network client.
private enum TaskStatusPreviewState: String, CaseIterable, Identifiable {
    case running = "執行中", paused = "等待補充", delivered = "成果交付", offline = "連接中斷"
    var id: String { rawValue }
    var symbol: String {
        switch self { case .running: "circle.dotted"; case .paused: "pause.circle"; case .delivered: "checkmark.circle"; case .offline: "wifi.slash" }
    }
    var title: String {
        switch self {
        case .running: "正在執行 · 檢查已有資料"
        case .paused: "已暫停 · 需要補充信息"
        case .delivered: "成果已交付 · 等待你檢查"
        case .offline: "連接中斷 · 狀態待核對"
        }
    }
    var detail: String {
        switch self {
        case .running: "已核對產品定位與現有功能，正在整理需要補齊的部分。"
        case .paused: "方案主要面向個人用戶，還是企業團隊？確定後，我會接著整理。"
        case .delivered: "已保存《GuDuu 產品方案》版本 2。還有 1 項未驗證，已在成果說明中標出。"
        case .offline: "最後確認：正在整理待補齊部分。恢復連接後再核對執行結果。"
        }
    }
    var metadata: String {
        switch self {
        case .running: "已完成 2 項 · 執行位置：雲端"
        case .paused: "已有進度已保存 · 執行位置：雲端"
        case .delivered: "1 份成果 · 已保留歷史版本"
        case .offline: "最後確認狀態 · 不代表任務已停止"
        }
    }
    var primary: String {
        switch self { case .running: "查看進度"; case .paused: "補充要求"; case .delivered: "查看成果"; case .offline: "核對狀態" }
    }
    var secondary: String {
        switch self { case .running: "停止任務"; case .paused: "查看進度"; case .delivered: "提出修改"; case .offline: "查看記錄" }
    }
}

private struct TaskStatusPreviewScreen: View {
    @State private var state = TaskStatusPreviewState.running
    @State private var expanded = false
    @State private var showNotice = false
    var body: some View {
        VStack(spacing: 0) {
            header
            VStack(spacing: 7) {
                GuDuuSegmented("示例狀態", selection: $state,
                               options: TaskStatusPreviewState.allCases.map { ($0, $0.rawValue) })
                    .accessibilityIdentifier("taskPreview.states")
                Text("界面預覽 · 示例內容，未連接真實任務")
                    .font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
            }.padding(.horizontal, 20).padding(.bottom, 8)
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    HStack {
                        Spacer(minLength: 38)
                        Text("幫我整理一份 GuDuu 產品方案，保留已確定的方向，並列出需要補齊的部分。")
                            .font(.system(size: 15)).lineSpacing(5).padding(16)
                            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 20))
                    }.padding(.top, 16)
                    Text("> GuDuu").font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(TerminalTheme.accent).padding(.top, 26).padding(.bottom, 10)
                    Text("我會先核對現有內容，再整理成方案。任務進度和成果會保留在這裡。")
                        .font(.system(size: 15)).lineSpacing(5).padding(.bottom, 18)
                    taskCard
                    HStack(spacing: 22) {
                        Image(systemName: "doc.on.doc")
                        Image(systemName: "square.and.arrow.up")
                    }.font(.system(size: 14)).foregroundStyle(.secondary).padding(.top, 18).padding(.bottom, 24).accessibilityHidden(true)
                }.padding(.horizontal, 24)
            }
            composer
        }
        .foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
        .background(TerminalTheme.background.ignoresSafeArea())
        .onChange(of: state) { _, _ in expanded = false }
        .guduuDialog("僅界面預覽", isPresented: $showNotice) {
            Button("知道了", role: .cancel) {}
        } message: { Text("此按鈕未連接真實任務，不會發送請求或改變任務狀態。") }
    }
    private var header: some View {
        HStack {
            Button { showNotice = true } label: { Image(systemName: "line.3.horizontal").frame(width: 44, height: 44) }.accessibilityLabel("會話菜單")
            Spacer()
            VStack(spacing: 4) {
                GuDuuFaceView(diameter: 46)
                    .overlay(Circle().stroke(TerminalTheme.accent, lineWidth: 1.5))
                Text("GuDuu").font(.system(size: 11, design: .monospaced))
            }.padding(.leading, 44)
            Spacer()
            Button { showNotice = true } label: { Image(systemName: "folder").frame(width: 44, height: 44) }.accessibilityLabel("對話文件")
            Button { showNotice = true } label: { Image(systemName: "ellipsis").frame(width: 44, height: 44) }.accessibilityLabel("對話選項")
        }.buttonStyle(.plain).padding(.horizontal, 16).padding(.top, 5).padding(.bottom, 16)
    }
    private var taskCard: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text("任務")
                Spacer()
                Text(state == .offline ? "3 分鐘前更新" : state == .paused ? "1 分鐘前更新" : "剛剛更新")
            }.font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary).padding(.bottom, 12)
            Text("整理 GuDuu 產品方案").font(.system(size: 16, weight: .semibold)).padding(.bottom, 16)
            Label(state.title, systemImage: state.symbol)
                .font(.system(size: 14, weight: .medium)).foregroundStyle(TerminalTheme.accent)
                .fixedSize(horizontal: false, vertical: true)
            Text(state.detail).font(.system(size: 14)).lineSpacing(5).padding(.top, 9).padding(.bottom, 13)
            Text(state.metadata).font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary).padding(.bottom, 15)
            Divider()
            HStack(spacing: 10) {
                Button {
                    if state == .running { expanded.toggle() } else { showNotice = true }
                } label: {
                    HStack {
                        Text(state.primary)
                        Spacer()
                        Image(systemName: expanded ? "chevron.up" : "chevron.down")
                    }.padding(.horizontal, 13).frame(minHeight: 44)
                        .background(TerminalTheme.accent.opacity(0.09), in: RoundedRectangle(cornerRadius: 7))
                }.accessibilityIdentifier("taskPreview.primary")
                Button {
                    if state == .paused || state == .offline { expanded.toggle() } else { showNotice = true }
                } label: { Text(state.secondary).foregroundStyle(.secondary).padding(.horizontal, 10).frame(minHeight: 44) }
                    .accessibilityIdentifier("taskPreview.secondary")
            }.font(.system(size: 13, design: .monospaced)).buttonStyle(.plain).padding(.top, 12)
            if expanded {
                Divider().padding(.vertical, 14)
                VStack(alignment: .leading, spacing: 12) {
                    Label("已核對產品定位", systemImage: "checkmark")
                    Label("已整理現有功能", systemImage: "checkmark")
                    Label("最後記錄：核對待補齊部分", systemImage: "circle.dotted")
                    GuDuuDisclosure("查看操作記錄") {
                        Text("已讀取 2 份資料，結果已保存。\n示例記錄 · 不包含真實操作")
                            .font(.system(size: 12)).foregroundStyle(.secondary).padding(.top, 8)
                    }
                }.font(.system(size: 13)).accessibilityIdentifier("taskPreview.progress")
            }
        }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 13))
            .overlay(RoundedRectangle(cornerRadius: 13).stroke(TerminalTheme.ink.opacity(0.12), lineWidth: 1))
    }
    private var composer: some View {
        VStack(alignment: .leading, spacing: 13) {
            Text("和 GuDuu 說點什麼…").font(.system(size: 14)).foregroundStyle(.secondary).padding(.horizontal, 7).padding(.top, 4)
            HStack {
                Image(systemName: "plus").frame(width: 36, height: 36)
                Spacer()
                Image(systemName: "waveform").foregroundStyle(.tertiary).frame(width: 36, height: 36)
                Image(systemName: "arrow.up").frame(width: 36, height: 36)
                    .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: Circle())
            }.accessibilityHidden(true)
        }.padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 25))
            .overlay(RoundedRectangle(cornerRadius: 25).stroke(TerminalTheme.ink.opacity(0.1), lineWidth: 1))
            .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 8)
    }
}

#Preview("Task status · Phone") {
    TaskStatusPreviewScreen()
}
#endif
