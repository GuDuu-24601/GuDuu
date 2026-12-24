// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

struct NativeVerificationView: View {
    let authentication: NativeEmailAuthentication

    var body: some View {
        TerminalAuthStepView(
            page: authentication.page,
            managingPasskeys: authentication.managingPasskeys,
            busy: authentication.busy,
            failureKey: authentication.failureKey,
            resendAfter: authentication.resendAfter,
            onCancel: { authentication.cancel() },
            onSubmit: { action, values in await authentication.submit(action, values: values) }
        )
    }
}

/// Same form renderer for real server forms and explicitly isolated design fixtures.
struct TerminalAuthStepView: View {
    @Environment(\.serviceConnection) private var connection
    let page: NativeAuthPage?
    var managingPasskeys = false
    var busy = false
    var failureKey: String?
    var resendAfter = Date.distantPast
    var preview = false
    var onCancel: () -> Void = {}
    var onSubmit: (NativeAuthPage.Action, [String: String]) async -> Void = { _, _ in }
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var values: [String: String] = [:]
    @FocusState private var focusedField: String?

    private var fields: [NativeAuthPage.Field] { page?.actions.flatMap(\.fields) ?? [] }
    private var isCode: Bool { page?.step == .emailCode }
    private var isMFA: Bool { page?.step == .mfa }
    private var isConsent: Bool { page?.step == .consent }
    private var heading: String {
        if page?.step == .passkey { return PasskeyCopy.text("manage", language:language) }
        return AuthScreenCopy.text(isCode ? "verify" : isMFA ? "security" : isConsent ? "permission" : page?.step == .registration ? "profile" : "welcome",language)
    }

    var body: some View {
        AdaptiveAuthLayout(onBack:onCancel,preview:preview,expandPortrait:true,introduction:isCode ? "email" : isMFA ? "secure" : isConsent ? "consent" : page?.step == .registration ? "register" : "login") { large, portrait in
                VStack(alignment: .leading, spacing: 0) {
                    Text(heading).font(Dawn.active ? Dawn.page : .system(size:large ? 40 : 30,weight:.semibold)).padding(.bottom,24)

                    if let page {
                        // Preserve authoritative server explanations, scope and legal content.
                        if isCode && large {
                            Label(AuthScreenCopy.text("codeHint",language),systemImage:"envelope")
                                .font(.system(size:portrait ? 22 : 20)).foregroundStyle(.secondary).lineSpacing(5).padding(.bottom,28)
                        } else if isConsent {
                            Text(AuthScreenCopy.text("consentSignIn", language))
                                .font(.system(size: portrait ? 22 : large ? 20 : 15))
                                .foregroundStyle(.secondary).lineSpacing(5).padding(.bottom, 16)
                            GuDuuDisclosure(AuthScreenCopy.text("consentDetails", language)) {
                                VStack(alignment: .leading, spacing: 10) {
                                    AuthText(page.title).font(.headline)
                                    if !page.message.isEmpty { AuthText(page.message).lineSpacing(5).textSelection(.enabled) }
                                }.font(.subheadline).foregroundStyle(.secondary).padding(.vertical, 12)
                            }.padding(.bottom, 24)
                        } else {
                        AuthComment {
                            VStack(alignment: .leading, spacing: 10) {
                                AuthText(page.title).font(.system(size: portrait ? 22 : large ? 20 : 15, weight: .medium))
                                if !page.message.isEmpty {
                                    AuthText(page.message).font(.system(size: portrait ? 22 : large ? 20 : 13)).lineSpacing(5)
                                        .foregroundStyle(.secondary).textSelection(.enabled)
                                }
                            }
                        }.padding(.bottom, 24)
                        }
                        if let error = page.error { errorNotice(error, large:large) }
                        ForEach(page.legalLinks, id: \.self) { url in
                            Link(destination: url) { Text(verbatim: url.absoluteString).font(.footnote).underline() }
                                .padding(.bottom, 12)
                        }
                        ForEach(page.actions.filter { !(isCode && large && $0.resend) }) { action in
                            VStack(alignment: .leading, spacing: 12) {
                                ForEach(action.fields.filter { $0.kind != "identifier" }) { field in
                                    fieldView(field, large:large, portrait:portrait)
                                }
                                actionButton(action,large:large,portrait:portrait)
                                    .padding(.top, action.resend ? 0 : (portrait ? 28 : 12))
                            }.padding(.bottom, 14)
                        }
                        if isCode && large {
                            HStack(alignment:.center) {
                                ForEach(page.actions.filter(\.resend)) { action in actionButton(action,large:true,portrait:portrait) }
                                Spacer(minLength:16)
                                Button(managingPasskeys ? PasskeyCopy.text("back",language:language) : AuthCopy.text("Change email",language:language),action:onCancel)
                                    .font(.system(size:large ? 18 : 15)).frame(minHeight:44)
                            }.padding(.bottom,24)
                            if !page.message.isEmpty {
                                GuDuuDisclosure(AuthScreenCopy.text("codeHelp",language)) {
                                    AuthText(page.message).font(.system(size:18)).foregroundStyle(.secondary)
                                        .lineSpacing(6).textSelection(.enabled).padding(.top,12)
                                }.font(.system(size:18)).tint(TerminalTheme.accent)
                                    .padding(16).background(TerminalTheme.panel.opacity(0.7),in:RoundedRectangle(cornerRadius:12))
                            }
                        }
                    } else if busy {
                        TerminalLoading(AuthCopy.text("Connecting securely…", language: language)).padding(.vertical, 24)
                    }
                    if let failureKey { errorNotice(AuthCopy.localized(failureKey, language: language), large:large) }
                    if busy, page != nil {
                        AuthComment {
                            AuthText("Processing, please wait.")
                                .font(.system(size: 12, design: .monospaced)).foregroundStyle(.secondary)
                        }.padding(.vertical, 10)
                    }
                    if !(isCode && large) {
                    Button(action: onCancel) {
                        HStack(spacing: 10) {
                            Image(systemName: "arrow.left")
                                .font(.system(size: large ? 18 : 14, weight: .medium))
                            Text(managingPasskeys ? PasskeyCopy.text("back", language:language) : AuthCopy.text(isCode ? "Change email" : "Back to sign in", language: language))
                                .font(.system(size: large ? 18 : 15, weight: .medium))
                        }
                        .foregroundStyle(TerminalTheme.ink.opacity(0.8))
                        .padding(.horizontal, 16)
                        .frame(maxWidth: .infinity, minHeight: portrait ? 76 : large ? 64 : 54)
                        .background(TerminalTheme.panel.opacity(0.5), in: RoundedRectangle(cornerRadius: 12))
                        .overlay {
                            RoundedRectangle(cornerRadius: 12)
                                .strokeBorder(TerminalTheme.ink.opacity(0.16), lineWidth: 1)
                        }
                        .contentShape(RoundedRectangle(cornerRadius: 12))
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("auth.backToSignIn")
                    .padding(.top, 8)
                    }
                }
        }
        .foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
        .background(TerminalTheme.background.ignoresSafeArea()).modifier(AuthAppearance())
        // Preserve input after errors and resend; discard values only on a different form.
        .onChange(of: Array(Set(fields.map(\.name))).sorted()) { _, _ in values = [:] }
    }

    private func actionButton(_ action:NativeAuthPage.Action,large:Bool,portrait:Bool) -> some View {
                                TimelineView(.periodic(from: .now, by: 1)) { context in
                                    let seconds = max(0, Int(ceil(resendAfter.timeIntervalSince(context.date))))
                                    Button {
                                        focusedField = nil
                                        Task { await onSubmit(action, values) }
                                    } label: {
                                        HStack(spacing: 10) {
                                            if busy && !action.resend { TerminalLoading(color: TerminalTheme.buttonInk) }
                                            Text(verbatim: action.resend ? AuthScreenCopy.text("resend",language) : (isConsent && ["Continue", "繼續", "\u{7ee7}\u{7eed}", "Agree and continue", "同意並繼續", "同意\u{5e76}\u{7ee7}\u{7eed}"].contains(action.title) ? AuthScreenCopy.text("consentContinue", language) : AuthCopy.text(action.title, language: language)))
                                                .font(.system(size: action.resend ? (large ? 18 : 12) : (portrait ? 22 : large ? 20 : 16), weight: .medium, design: .default))
                                            if action.resend {
                                                Text(seconds > 0 ? "· \(seconds)s" : "↻").monospacedDigit()
                                            } else {
                                                Image(systemName:"arrow.right").font(.system(size:large ? 20 : 14))
                                            }
                                        }
                                        .padding(.horizontal, action.resend ? 0 : 16).frame(maxWidth:action.resend ? nil : .infinity,minHeight: action.resend ? 44 : (portrait ? 76 : large ? 64 : 54))
                                        .foregroundStyle(action.resend ? TerminalTheme.accent : TerminalTheme.buttonInk)
                                        .background(action.resend ? Color.clear : TerminalTheme.button, in: RoundedRectangle(cornerRadius: Dawn.active ? 40 : 12))

                                    }
                                    .disabled(busy || connection?.phase == .offline || (action.resend && seconds > 0))
                                    .opacity(connection?.phase == .offline || (action.resend && seconds > 0) ? 0.55 : 1)
                                }
    }

    @ViewBuilder private func fieldView(_ field: NativeAuthPage.Field, large:Bool, portrait:Bool) -> some View {
        if field.kind == "checkbox" {
            GuDuuToggle(isOn: Binding(get: { values[field.name] == "true" }, set: { values[field.name] = $0 ? "true" : "false" })) {
                AuthText(field.label).font(.system(size: portrait ? 22 : large ? 20 : 13)).fixedSize(horizontal: false, vertical: true)
            }.disabled(busy || field.readOnly).padding(.vertical, 6)
        } else {
            Text(verbatim: field.kind == "code" ? AuthScreenCopy.text("code",language) : AuthCopy.text(field.label, language: language)).font(.system(size:portrait ? 22 : large ? 20 : 14,weight:.medium)).foregroundStyle(.secondary)
            HStack(spacing: 10) {
                TextField((field.kind == "code" && language == "en") ? "Verification code" : AuthCopy.text(field.kind == "code" ? "Enter verification code" : field.label, language: language),
                          text: Binding(get: { values[field.name] ?? field.value }, set: { values[field.name] = field.kind == "code" ? String($0.filter { $0.isASCII && $0.isNumber }.prefix(6)) : String($0.prefix(1024)) }))
                    .textContentType(["code","mfa"].contains(field.kind) ? .oneTimeCode : .username)
                    .keyboardType(field.kind == "code" ? .numberPad : .default)
                    .submitLabel(.continue)
                    .onSubmit { if !busy, let action = page?.actions.first(where:{ !$0.resend }) { Task { await onSubmit(action,values) } } }
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .multilineTextAlignment(large && field.kind == "code" ? .center : .leading)
                    .font(.system(size: field.kind == "code" ? (large ? 32 : 22) : (portrait ? 24 : large ? 22 : 16), design: field.kind == "code" ? .monospaced : .default))
                    .focused($focusedField, equals: field.name)
                    .disabled(field.readOnly || busy)
                    .accessibilityIdentifier("native." + field.name)
            }.padding(16).frame(minHeight: portrait ? 76 : (large ? (field.kind == "code" ? 76 : 64) : 56))
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(TerminalTheme.accent.opacity(0.35)))
        }
    }

    private func errorNotice(_ message: String, large:Bool) -> some View {
        Label(AuthCopy.text(message, language: language), systemImage: "exclamationmark.circle")
            .font(.system(size: large ? 20 : 13)).foregroundStyle(TerminalTheme.error)
            .padding(14).frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.red.opacity(0.07), in: RoundedRectangle(cornerRadius: 12))
            .padding(.bottom, 16)
            .accessibilityIdentifier("auth.step.error")
    }
}

struct TerminalAuthHeader: View {
    @Environment(\.horizontalSizeClass) private var sizeClass
    @AppStorage("guduu.auth.dark") private var dark = true
    @State private var menuOpen = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var preview = false
    var onBack: (() -> Void)?
    /// Only the appearance, language and connection controls: the page itself carries the brand.
    var minimal = false
    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if !minimal { HStack(spacing: 8) {
                    GuDuuTerminalMark(ink: TerminalTheme.ink, accent: TerminalTheme.accent)
                        .frame(width: sizeClass == .compact ? 36 : 56, height: sizeClass == .compact ? 36 : 56)
                    VStack(alignment: .leading, spacing: 4) {
                        Text("GuDuu OS").font(Dawn.active ? Dawn.section : .system(size: sizeClass == .compact ? 22 : 32, weight: .semibold))
                        Text(AuthScreenCopy.text("sovereign", language)).font(.system(size: sizeClass == .compact ? 10 : 13)).foregroundStyle(.secondary)
                    }.lineLimit(1).minimumScaleFactor(0.7)
                }
                .frame(minHeight: 88) }
                Spacer(minLength: 0)
                VStack(alignment: .trailing, spacing: 0) {
                    HStack(spacing: 4) {
                        Button { dark.toggle() } label: {
                            Image(systemName: dark ? "sun.max" : "moon").frame(width: 44, height: 44).dawnCircle()
                        }.accessibilityLabel(AuthCopy.text(dark ? "Light appearance" : "Dark appearance", language: language))
                        Button { menuOpen.toggle() } label: {
                            Image(systemName: "globe").frame(width: 44, height: 44).dawnCircle()
                        }.accessibilityLabel(AuthCopy.text("Choose language", language: language))
                        if let onBack {
                            Button(action: onBack) { TerminalControlIcon(symbol: "xmark") }
                                .accessibilityLabel(AuthCopy.text("Cancel", language: language))
                        }
                    }
                    ServiceConnectionBar(compact: true)
                        .padding(.trailing, onBack == nil ? 0 : 48)
                }
            }
            if !minimal { Rectangle().fill(TerminalTheme.ink.opacity(0.15)).frame(height: 1) }
        }
        .overlay(alignment: .topTrailing) {
            if menuOpen {
                AuthLanguageMenu(language: $language, open: $menuOpen)
                    .padding(.top, 50).padding(.trailing, onBack == nil ? 0 : 52)
            }
        }.zIndex(10)
    }
}

struct TerminalAuthFooter: View {
    var body: some View {
        VStack(spacing: 16) {
            Rectangle().fill(TerminalTheme.ink.opacity(0.15)).frame(height: 1)
            HStack { Text("GuDuu OS"); Spacer(); Text("© GUDUUOS INC.") }
                .font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
        }
    }
}

/// One presentation for the login, verification, registration and consent forms.
/// The server-owned fields and actions stay in their existing renderers.
struct AdaptiveAuthLayout<Content: View>: View {
    var onBack: (() -> Void)? = nil
    var preview = false
    var expandPortrait = false
    var singleColumn = false
    var introduction = "login"
    @ViewBuilder var content: (Bool, Bool) -> Content
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var body: some View {
        GeometryReader { geometry in
            let portraitPad = UIDevice.current.userInterfaceIdiom == .pad
                && geometry.size.height > geometry.size.width
            let wide = !singleColumn && geometry.size.width >= 900 && !portraitPad
            VStack(spacing:0) {
                TerminalAuthHeader(preview:preview,onBack:onBack)
                    .padding(.horizontal,wide ? 40 : 24).padding(.top,12)
                    .frame(maxWidth:1200).zIndex(10)
                ScrollView {
                    HStack(alignment:.center,spacing:wide ? 80 : 0) {
                        if wide {
                            VStack(alignment:.leading,spacing:28) {
                                Text(AuthScreenCopy.text(introduction == "login" ? "hero" : introduction + "Hero",language)).font(Dawn.active ? Dawn.page : .system(size:40,weight:.semibold)).fixedSize(horizontal:false,vertical:true)
                                Text(AuthScreenCopy.text(introduction == "login" ? "subtitle" : introduction + "Intro",language)).font(.system(size:20)).foregroundStyle(.secondary).lineSpacing(6)
                                if introduction == "login" {
                                VStack(alignment:.leading,spacing:20) {
                                    feature("chat","bubble.left.and.bubble.right")
                                    feature("workspace","rectangle.3.group")
                                    feature("memory","sparkle")
                                }.padding(.top,12)
                                }
                            }.frame(maxWidth:380,alignment:.leading)
                        }
                        content(wide || (portraitPad && expandPortrait), portraitPad && expandPortrait)
                            .frame(maxWidth:portraitPad && expandPortrait ? 760 : (wide ? 480 : 440),alignment:.leading)
                    }.frame(maxWidth:1120)
                        .padding(.horizontal,wide ? 48 : 24).padding(.top,wide ? 48 : 36).padding(.bottom,wide ? 48 : 36)
                        .frame(maxWidth:.infinity,minHeight:max(0,geometry.size.height - 160))
                    Text("© GUDUUOS INC.").font(.system(size:11)).foregroundStyle(.secondary).padding(.bottom,20)
                }.scrollDismissesKeyboard(.interactively)
            }.frame(maxWidth:.infinity)
        }.background(alignment: .top) {
            if Dawn.active { DawnHaze().frame(height: 430) }
        }.background(TerminalTheme.background.ignoresSafeArea())
    }
    private func feature(_ key:String,_ symbol:String) -> some View {
        HStack(spacing:14) {
            Image(systemName:symbol).font(.system(size:18)).frame(width:24).foregroundStyle(TerminalTheme.accent)
            Text(AuthScreenCopy.text(key,language)).font(.system(size:20)).foregroundStyle(.secondary)
        }
    }
}

enum AuthScreenCopy {
    static func text(_ key:String,_ language:String) -> String {
        let values:[String:[String]] = AuthCopy.variantTable("AuthScreenCopy.values", languages: ["zh-Hant", "en", "ja", "ko"])
        return values[key]?[ ["zh-Hant","en","ja","ko"].firstIndex(of:language) ?? 1 ] ?? key
    }
}
