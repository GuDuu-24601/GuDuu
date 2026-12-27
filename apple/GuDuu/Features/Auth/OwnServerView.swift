// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// The sign-in page's server button, top left: GuDuu's own service by default, or the
/// person's own server, highlighted. It opens the choice; nothing changes until confirmed.
struct ServerPill: View {
    let language: String
    @State private var open = false
    private var choice: ServerChoice { ServerChoice.shared }

    var body: some View {
        let own = choice.server
        Button { open = true } label: {
            HStack(spacing: 6) {
                Image(systemName: own == nil ? "cloud" : "server.rack").font(.system(size: 13, weight: .medium))
                Text(own?.name ?? OwnServerCopy.text("officialShort", language))
                    .font(.system(size: 14, weight: .medium)).lineLimit(1).truncationMode(.middle)
                Image(systemName: "chevron.down").font(.system(size: 11, weight: .semibold))
            }
            .padding(.horizontal, 14).frame(height: 32)
            .foregroundStyle(own == nil ? TerminalTheme.ink : TerminalTheme.accent)
            .background(own == nil ? TerminalTheme.panel : TerminalTheme.accent.opacity(0.12), in: Capsule())
            .overlay(Capsule().stroke(own == nil ? TerminalTheme.border : TerminalTheme.accent.opacity(0.45)))
            .frame(maxWidth: 220, alignment: .leading)
        }
        .buttonStyle(.plain).frame(minHeight: 44)
        .accessibilityLabel(OwnServerCopy.text("chooseServer", language) + ", "
                            + (own?.name ?? OwnServerCopy.text("officialShort", language)))
        .accessibilityIdentifier("login.ownServer")
        .sheet(isPresented: $open) { OwnServerView(language: language) }
    }
}

struct OwnServerView: View {
    let language: String
    var probe = ServerProbe()
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var busy = false
    @State private var contentHeight: CGFloat = 230
    @State private var failure: ServerProbe.Failure?
    @State private var candidate: ServerProbe.Candidate?
    /// Which card is chosen in this sheet; the address field belongs to "Your own server".
    @State private var picksOwn = ServerChoice.shared.server != nil
    @FocusState private var focused: Bool
    private var choice: ServerChoice { ServerChoice.shared }
    private func t(_ key: String) -> String { OwnServerCopy.text(key, language) }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    if let candidate { confirmation(candidate) } else { entry }
                }.padding(24).frame(maxWidth: 520).frame(maxWidth: .infinity)
                    .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { contentHeight = $0 }
            }
            .background(TerminalTheme.background)
            .guduuSheetBar(t("chooseServer")) {
                Button(t("cancel")) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
            }
        }
        .tint(TerminalTheme.accent).modifier(AuthAppearance())
        .modifier(FittedWindow(width: 560, height: contentHeight + 54, active: Duet.desk))
    }

    @ViewBuilder private var entry: some View {
        // GuDuu's own service first: the default most people keep.
        option(selected: !picksOwn, symbol: "cloud", title: t("officialNode"), detail: t("officialDetail"),
               identifier: "ownServer.pickOfficial", choose: { picksOwn = false; failure = nil; focused = false }) {
            if choice.server != nil && !picksOwn {
                Button(t("switch")) { choice.useOfficial(); dismiss() }
                    .buttonStyle(TerminalActionStyle()).accessibilityIdentifier("ownServer.official")
            }
        }
        option(selected: picksOwn, symbol: "server.rack", title: t("title"),
               detail: choice.server.map { t("inUse") + " · " + $0.name } ?? t("ownDetail"),
               identifier: "ownServer.pickOwn", choose: { picksOwn = true; focused = true }) { EmptyView() }
        if picksOwn { ownAddress }
    }

    @ViewBuilder private var ownAddress: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(t(choice.server == nil ? "address" : "otherAddress")).font(.system(size: 13, weight: .medium))
            TextField("192.168.1.20", text: $address)
                .font(.system(size: 17)).keyboardType(.URL).textContentType(.URL)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .focused($focused).submitLabel(.go).onSubmit { connect() }
                .padding(.horizontal, 14).frame(minHeight: 44)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(focused ? TerminalTheme.accent : TerminalTheme.border))
                .accessibilityIdentifier("ownServer.address")
            Text(t("addressHelp")).font(.system(size: 12)).foregroundStyle(TerminalTheme.secondary)
        }
        if let failure {
            GuDuuNotice(t("error." + String(describing: failure)))
                .accessibilityIdentifier("ownServer.error")
        }
        Button { connect() } label: {
            Group { if busy { TerminalLoading(color: TerminalTheme.buttonInk) } else { Text(t("connect")) } }
                .frame(maxWidth: .infinity)
        }.buttonStyle(TerminalActionStyle(primary: true))
            .disabled(busy || address.trimmingCharacters(in: .whitespaces).isEmpty)
            .accessibilityIdentifier("ownServer.connect")
    }

    @ViewBuilder private func confirmation(_ candidate: ServerProbe.Candidate) -> some View {
        let server = candidate.server
        card {
            Label(server.name, systemImage: "server.rack").font(.system(size: 17, weight: .semibold))
            Text(server.origin.absoluteString).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
        }
        if let pin = server.pin {
            VStack(alignment: .leading, spacing: 10) {
                Text(t("compare")).font(.system(size: 15, weight: .semibold))
                Text(t("compareHelp")).font(.system(size: 14)).foregroundStyle(TerminalTheme.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Text(Self.grouped(ServerTrust.formatted(pin)))
                    .font(.system(size: 14, design: .monospaced)).foregroundStyle(TerminalTheme.ink)
                    .textSelection(.enabled).lineSpacing(4)
                    .padding(14).frame(maxWidth: .infinity, alignment: .leading)
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(TerminalTheme.border))
                    .accessibilityIdentifier("ownServer.fingerprint")
                Label(t("mismatch"), systemImage: "exclamationmark.triangle")
                    .font(.system(size: 13)).foregroundStyle(TerminalTheme.warning)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else {
            Label(t("publicCertificate"), systemImage: "checkmark.seal")
                .font(.system(size: 14)).foregroundStyle(TerminalTheme.success)
        }
        Text(t("separate")).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
            .fixedSize(horizontal: false, vertical: true)
        VStack(spacing: 10) {
            Button { choice.use(server); dismiss() } label: {
                Text(server.pin == nil ? t("use") : t("trust")).frame(maxWidth: .infinity)
            }.buttonStyle(TerminalActionStyle(primary: true)).accessibilityIdentifier("ownServer.trust")
            Button { self.candidate = nil } label: { Text(t("back")).frame(maxWidth: .infinity) }
                .buttonStyle(TerminalActionStyle())
        }
    }

    /// One server choice: tapping it chooses it; the chosen one is outlined and checked.
    private func option<Trailing: View>(selected: Bool, symbol: String, title: String, detail: String,
                                        identifier: String, choose: @escaping () -> Void,
                                        @ViewBuilder trailing: () -> Trailing) -> some View {
        HStack(spacing: 12) {
            Image(systemName: symbol).font(.system(size: 18, weight: .medium))
                .foregroundStyle(selected ? TerminalTheme.accent : TerminalTheme.ink).frame(width: 28)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.system(size: 15, weight: .semibold))
                Text(detail).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary).lineLimit(2)
            }
            Spacer(minLength: 8)
            trailing()
            if selected { Image(systemName: "checkmark").font(.system(size: 15, weight: .semibold)).foregroundStyle(TerminalTheme.accent) }
        }
        .padding(16).frame(maxWidth: .infinity, alignment: .leading)
        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(selected ? TerminalTheme.accent : TerminalTheme.border, lineWidth: selected ? 1.5 : 1))
        .contentShape(RoundedRectangle(cornerRadius: 12))
        .onTapGesture { withAnimation(.easeOut(duration: 0.15)) { choose() } }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(title)
        .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
        .accessibilityAction { choose() }
        .accessibilityIdentifier(identifier)
    }

    private func card<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8, content: content)
            .padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(TerminalTheme.border))
    }

    private func connect() {
        guard !busy else { return }
        busy = true; failure = nil; focused = false
        Task {
            defer { busy = false }
            do { candidate = try await probe.connect(address) }
            catch { failure = error as? ServerProbe.Failure ?? .unreachable }
        }
    }

    /// Eight pairs per line, so the value is easy to compare part by part.
    nonisolated static func grouped(_ fingerprint: String) -> String {
        let pairs = fingerprint.split(separator: ":").map(String.init)
        return stride(from: 0, to: pairs.count, by: 8).map { pairs[$0..<min($0 + 8, pairs.count)].joined(separator: ":") }
            .joined(separator: "\n")
    }
}

enum OwnServerCopy {
    /// English keys of AuthCopy.xcstrings, which carries zh-Hant, en, ja and ko.
    private static let keys: [String: String] = [
        "officialShort": "GuDuu official",
        "chooseServer": "Choose server",
        "officialNode": "GuDuu's own service",
        "officialDetail": "Recommended · no setup",
        "ownDetail": "Installed GuDuu yourself? Enter its address below.",
        "inUse": "In use",
        "switch": "Switch",
        "otherAddress": "Use a different server",
        "emailOnly": "This server signs in by email or GuDuu ID only.",
        "title": "Your own server",
        "cancel": "Cancel",
        "official": "Use GuDuu's own service",
        "address": "Server address",
        "addressHelp": "An IP address or domain, such as 192.168.1.20 or node.example.com.",
        "connect": "Connect",
        "compare": "Compare the server fingerprint",
        "compareHelp": "This server uses its own certificate. Compare it with the fingerprint shown when installation finished; continue only if every part matches.",
        "mismatch": "If they differ, someone may be impersonating your server. Do not continue.",
        "publicCertificate": "This server uses a publicly trusted certificate.",
        "separate": "Accounts on this server are separate from GuDuu accounts; you'll sign in again after switching. After signing in, the server's administrator sets its model in Server settings.",
        "trust": "Fingerprint matches — trust and use",
        "use": "Use this server",
        "back": "Back",
        "error.address": "Enter an IP address or domain without a path.",
        "error.unreachable": "Couldn't reach this address. Check that the server is running and this device can reach its port 443.",
        "error.certificate": "This server's certificate isn't valid.",
        "error.notGuDuu": "This address isn't a self-hosted GuDuu server, or its installation is too old.",
    ]

    static func text(_ key: String, _ language: String) -> String {
        guard let english = keys[key] else { return key }
        return AuthCopy.interface(english, language: language)
    }
}
