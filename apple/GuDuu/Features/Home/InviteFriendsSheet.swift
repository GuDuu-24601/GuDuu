// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// What a friend receives: where to get GuDuu, and the number that adds the sender.
struct FriendInvitation {
    static let site = "https://www.guduu.co/"
    let number: String
    let language: String
    /// The sender's own link while invitations are open; otherwise the public site.
    var link = FriendInvitation.site
    /// Whether credits are already being paid, so that a post never promises "once GuDuu launches" afterwards.
    var paying = false

    var text: String {
        number.isEmpty ? AuthCopy.format("Join me on GuDuu: %@", language: language, link)
            : AuthCopy.format("Join me on GuDuu: %@\nMy GuDuu number: %@", language: language, link, number)
    }
    /// A public post says that both sides are rewarded, because readers must be able to tell.
    var post: String {
        AuthCopy.format(paying ? "I'm using GuDuu, an AI partner of my own. Join with my link and we can both get credits: %@"
                        : "I'm using GuDuu, an AI partner of my own. Join with my link and we can both get credits once GuDuu officially launches: %@",
                        language: language, link)
    }
    private func encoded(_ value: String) -> String {
        value.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-._~"))) ?? ""
    }
    /// Opens the other app, or its website when the app is not installed, with the text filled in.
    /// The user always presses send or post there; GuDuu never reads or posts anything.
    func url(_ place: InvitePlace) -> URL? {
        switch place {
        case .messages: URL(string: "sms:&body=" + encoded(text))
        case .whatsApp: URL(string: "https://wa.me/?text=" + encoded(text))
        case .line: URL(string: "https://line.me/R/share?text=" + encoded(text))
        case .telegram:
            // Telegram puts the link on a line of its own.
            URL(string: "https://t.me/share/url?url=" + encoded(link) + "&text=" + encoded(
                AuthCopy.text("Join me on GuDuu", language: language)
                    + (number.isEmpty ? "" : "\n" + AuthCopy.text("My GuDuu number", language: language) + ": " + number)))
        case .x: URL(string: "https://x.com/intent/post?text=" + encoded(post))
        case .threads: URL(string: "https://www.threads.com/intent/post?text=" + encoded(post))
        case .facebook: URL(string: "https://www.facebook.com/sharer/sharer.php?u=" + encoded(link))  // Facebook takes no text.
        }
    }
}

enum InvitePlace: String, CaseIterable {
    case messages, whatsApp, line, telegram, x, threads, facebook
    static let friends: [InvitePlace] = [.messages, .whatsApp, .line, .telegram]
    static let everyone: [InvitePlace] = [.x, .threads, .facebook]
    var name: String {
        switch self {
        case .messages: "Messages"
        case .whatsApp: "WhatsApp"
        case .line: "LINE"
        case .telegram: "Telegram"
        case .x: "X"
        case .threads: "Threads"
        case .facebook: "Facebook"
        }
    }
    /// Plain symbols and letters, not the companies' logos.
    @ViewBuilder var mark: some View {
        switch self {
        case .messages: Image(systemName: "message").font(.system(size: 20))
        case .whatsApp: Image(systemName: "phone.bubble").font(.system(size: 20))
        case .line: Image(systemName: "ellipsis.bubble").font(.system(size: 20))
        case .telegram: Image(systemName: "paperplane").font(.system(size: 20))
        case .x: Text(verbatim: "X").font(.system(size: 20, weight: .semibold))
        case .threads: Text(verbatim: "@").font(.system(size: 21, weight: .medium))
        case .facebook: Text(verbatim: "f").font(.system(size: 23, weight: .semibold))
        }
    }
}

/// The sender's own link and progress, as the server reports it. Nothing here grants credits.
struct InviteCampaign: Equatable {
    static let path = "/personal-ai/invites/v1"
    static let shortSite = "https://guduu.co/"
    let state: String
    let link: String
    let places: Int
    let used: Int
    let active: Int
    let unlockAt: Int
    let publicOpen: Bool
    let invited: Bool
    let friendCredits: Int
    let nextOpens: Date?
    let rewards: InviteRewards

    init(_ value: NodeJSON, origin: URL) throws {
        func count(_ value: NodeJSON) throws -> Int {
            guard case .number(let number) = value, (0...1_000_000).contains(number) else { throw AuthFailure.invalidResponse }
            return Int(number)
        }
        let code = value["code"].text, link = value["link"].text
        let base = origin.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        var links = [base + "/i/" + code]
        // guduu.co forwards number links to GuDuu's own server, so no other server may use it.
        if origin == AuthConfiguration.production.origin, code.count != 8 || code.allSatisfy(\.isNumber) || code.contains("-") {
            links.append(Self.shortSite + code)
        }
        // The link goes to friends, so it must be this server's own address and nothing else.
        guard ["open", "today_full", "full", "paused", "ended", "draft"].contains(value["state"].text), code == Self.code(code), links.contains(link) else { throw AuthFailure.invalidResponse }
        state = value["state"].text; self.link = link
        places = try count(value["cards"]); used = try count(value["cards_used"])
        active = try count(value["active"]); unlockAt = try count(value["unlock_at"])
        publicOpen = value["public_open"].flag
        if case .object = value["invited"] { invited = true } else { invited = false }
        friendCredits = try count(value["rewards"]["friend"])
        rewards = InviteRewards(value["rewards"])
        let opens = value["next_opens"].number
        nextOpens = opens > 0 ? Date(timeIntervalSince1970: opens) : nil
    }

    /// Accepts a typed code or a whole pasted link: a GuDuu number (public link), a number and four
    /// characters (private link), or eight characters. The alphabet leaves out 0, 1, I, L and O.
    static func code(_ typed: String) -> String? {
        let last = typed.trimmingCharacters(in: .whitespacesAndNewlines).split(separator: "/").last.map(String.init)?.uppercased() ?? ""
        return last.wholeMatch(of: /[1-9][0-9]{1,11}(-[2-9A-HJKMNP-Z]{4})?|[2-9A-HJKMNP-Z]{8}/) != nil ? last : nil
    }
    var placesLeft: Int { max(0, places - used) }
    /// Whether a friend who opens the link now could accept.
    var usable: Bool { state == "open" && (placesLeft > 0 || publicOpen) }
    /// Strangers would take the five private places, so a link is posted in public only once it is public.
    var postable: Bool { usable && publicOpen }
    var notice: String? {
        switch state {
        case "today_full": "Today's places have all been taken. Your link works again tomorrow."
        case "full": "So many people joined that every place this season has been taken."
        case "paused": "Invitations are paused. Anything already accepted is not affected."
        case "ended": "This season has ended."
        case "draft": "The invitation campaign has not started yet."
        default: usable ? nil : "Your invitations are all used. More open once 3 friends are really using GuDuu."
        }
    }
    static func refusal(_ code: String) -> String {
        switch code {
        case "INVITE_CODE_INVALID": "This code is not valid."
        case "INVITE_ALREADY_USED": "This account has already accepted another invitation."
        case "INVITE_SELF": "This is your own code."
        case "INVITE_NEW_ACCOUNTS_ONLY": "Codes are for people who joined GuDuu within the last 7 days."
        case "INVITE_SENDER_FULL": "Your friend's invitations have all been used."
        case "INVITE_TODAY_FULL": "Today's places have all been taken. Please come back tomorrow."
        case "INVITE_FULL", "INVITE_PAUSED", "INVITE_ENDED", "INVITE_DRAFT": "Invitations cannot be accepted right now."
        default: "The code could not be checked. Please try again."
        }
    }
}

/// What invitations have brought this account so far. Servers that give no rewards leave all of it out.
struct InviteRewards: Equatable {
    /// Rewards are being given now: the operator has announced the formal launch.
    let paying: Bool
    let credits: Int
    /// Pro months waiting on the account, and what is left of one that a paid plan interrupted.
    let saved: Int
    let partialDays: Int
    /// The Pro month in use now.
    let running: ClosedRange<Date>?
    /// The end of the paid plan that saved months wait for, and whether it renews.
    let planEnds: Date?
    let planRenews: Bool

    init(_ value: NodeJSON) {
        func count(_ value: NodeJSON) -> Int { (0...1_000_000_000).contains(value.number) ? Int(value.number) : 0 }
        func date(_ value: NodeJSON) -> Date? { value.number > 0 && value.number < 253402300800 ? Date(timeIntervalSince1970: value.number) : nil }
        paying = value["paid_out"].flag
        credits = count(value["received_credits"])
        let months = value["pro_months"]
        saved = count(months["saved"]); partialDays = count(months["partial_days"])
        if let starts = date(months["running"]["starts"]), let ends = date(months["running"]["ends"]), starts < ends { running = starts...ends } else { running = nil }
        planEnds = date(months["plan"]["ends"]); planRenews = months["plan"]["renews"].flag
    }
    var visible: Bool { paying || credits > 0 || saved > 0 || running != nil }
    /// When a saved month starts. The server decides; this only explains it.
    func note(language: String) -> String? {
        guard saved > 0 else { return nil }
        if running != nil { return AuthCopy.interface("The next one starts when this month ends.", language: language) }
        guard let planEnds else { return AuthCopy.interface("It starts by itself soon.", language: language) }
        return AuthCopy.format(planRenews ? "Your paid plan runs until %@ and then renews. A Pro month is kept for you and starts by itself once your plan ends."
                               : "Your paid plan runs until %@. Then a Pro month starts by itself.", language: language, Self.day(planEnds, language))
    }
    static func day(_ date: Date, _ language: String) -> String {
        date.formatted(.dateTime.year().month().day().locale(Locale(identifier: language)))
    }
}

/// Opened from the top bar. Nothing is sent until the user finishes in the app they picked.
struct InviteFriendsSheet: View {
    let number: String
    var api: HomeAPI?
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var copied = ""
    @State private var showCode = false
    @State private var campaign: InviteCampaign?
    @State private var unavailable = false
    /// The server answered that it has no campaign.
    @State private var missing = false
    @State private var typedCode = ""
    @State private var claiming = false
    @State private var claimMessage = ""
    @State private var detent = PresentationDetent.height(440)
    /// The Mac's window is as tall as this and the title above it, so nothing is cut off.
    @State private var contentHeight: CGFloat = 562
    private var invitation: FriendInvitation {
        FriendInvitation(number: number, language: language, link: campaign.flatMap { $0.usable ? $0.link : nil } ?? FriendInvitation.site,
                         paying: campaign?.rewards.paying == true)
    }
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }

    var body: some View {
        ScrollView {
            Group { if Duet.desk { wide } else { tall } }
                .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { contentHeight = $0 }
        }.scrollBounceBehavior(.basedOnSize)
            .safeAreaInset(edge: .top, spacing: 0) { title }
            .background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .modifier(FittedWindow(width: Duet.desk ? 900 : 620, height: contentHeight + 78))
            .presentationDetents([.height(440), .large], selection: $detent).presentationDragIndicator(.visible)
            .sheet(isPresented: $showCode) { SocialMyCode(number: number) }
            .task { await load() }
    }

    /// iPhone and iPad: one column.
    private var tall: some View {
        VStack(spacing: 24) {
            HStack(spacing: 14) {
                ForEach([GuDuuExpression.idea, .happy, .celebrating], id: \.self) { GuDuuFaceView(expression: $0, diameter: 84) }
            }.padding(.top, 12).accessibilityHidden(true)
            if let campaign, campaign.usable {
                copyRow(t("My invitation link"), campaign.link.replacingOccurrences(of: "https://", with: ""), copying: campaign.link, as: "link")
            }
            // The invitation link already ends with the number.
            if !number.isEmpty, campaign?.usable != true || campaign?.link.contains(number) != true {
                copyRow(t("My GuDuu number"), number, copying: number, as: "number")
            }
            if campaign?.usable != true {
                Text(t(number.isEmpty ? "Send friends the link to get GuDuu." : "Friends can get GuDuu from the link, then add you with this number."))
                    .font(.system(size: 15)).foregroundStyle(TerminalTheme.secondary)
                    .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
            }
            if let campaign {
                if campaign.rewards.visible { received(campaign.rewards) }
                progress(campaign)
            }
            else if unavailable { retryLink }
            Divider()
            social
            destinations
            if let campaign, campaign.state == "open", !campaign.invited || !claimMessage.isEmpty { codeEntry }
        }.padding(.horizontal, 24).padding(.bottom, 24).frame(maxWidth: 560).frame(maxWidth: .infinity)
    }

    /// Mac: two columns, the same whether the campaign has loaded or not; what is not known yet shows a dash.
    /// The number is not shown here; the text a friend receives still carries it.
    private var wide: some View {
        HStack(alignment: campaignless ? .center : .top, spacing: 32) {
            VStack(spacing: 22) {
                HStack(spacing: 14) {
                    GuDuuFaceView(expression: .celebrating, diameter: 104)
                    GuDuuWordmark().frame(width: 194, height: 52)
                }.accessibilityHidden(true)
                if let campaign, campaign.usable {
                    copyRow(t("My invitation link"), campaign.link.replacingOccurrences(of: "https://", with: ""), copying: campaign.link, as: "link")
                } else if campaign == nil, !missing {
                    pendingLink
                } else {
                    copyRow("GuDuu", "www.guduu.co", copying: FriendInvitation.site, as: "site")
                }
                if !campaignless { shareGrid }
            }.frame(maxWidth: .infinity)
            Rectangle().fill(TerminalTheme.border).frame(width: 1).frame(maxHeight: .infinity)
            VStack(spacing: 18) {
                if campaignless { shareGrid } else {
                    if let campaign, campaign.rewards.visible { received(campaign.rewards) }
                    if let campaign { progress(campaign) } else { pendingProgress }
                    if campaign == nil { codeEntry.disabled(true).opacity(0.45) }
                    else if let campaign, campaign.state == "open", !campaign.invited || !claimMessage.isEmpty { codeEntry }
                }
            }.frame(maxWidth: .infinity)
        }.fixedSize(horizontal: false, vertical: true).padding(.horizontal, 40).padding(.top, 16).padding(.bottom, 32)
    }
    /// A self-hosted server has no invitation campaign, so nothing about one is shown.
    private var campaignless: Bool { missing && api?.configuration.origin != AuthConfiguration.production.origin }
    private var pendingLink: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(t("My invitation link")).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
            if unavailable { retryLink.frame(height: 24) } else { Text(verbatim: "—").font(.system(size: 20, weight: .semibold)).frame(height: 24) }
        }.padding(.horizontal, 18).padding(.vertical, 14).frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 20))
            .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(TerminalTheme.border, lineWidth: 0.8))
    }
    private var pendingProgress: some View {
        VStack(alignment: .leading, spacing: 14) {
            if missing { Text(t("The invitation campaign has not started yet.")).font(.system(size: 15, weight: .medium)) }
            row(t("Friends joined"), "—", 0, 1)
            row(t("Friends really using GuDuu"), "—", 0, 1)
            small(t("A friend counts after using GuDuu on 3 different days within 7 days. At 3 friends, your link opens to everyone."))
        }.padding(18).frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 20))
            .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(TerminalTheme.border, lineWidth: 0.8))
            .accessibilityElement(children: .combine).accessibilityIdentifier("invite.progress")
    }
    private var retryLink: some View {
        Button { Task { await load() } } label: {
            Text(t("Your invitation link could not be loaded. Try again")).font(.system(size: 13)).foregroundStyle(TerminalTheme.accent)
        }.buttonStyle(.plain).accessibilityIdentifier("invite.retry")
    }
    /// The social apps first; sharing, copying and the QR code always start a row of their own.
    private var shareGrid: some View {
        VStack(spacing: 24) {
            LazyVGrid(columns: shareColumns, spacing: 24) { socialPlaces }
            LazyVGrid(columns: shareColumns, spacing: 24) { shareActions }
        }
    }
    private var shareColumns: [GridItem] { Array(repeating: GridItem(.flexible(), spacing: 8, alignment: .top), count: 4) }

    private func load() async {
        #if DEBUG
        let arguments = ProcessInfo.processInfo.arguments
        if api == nil, let index = arguments.firstIndex(of: "--invite-campaign") {
            campaign = .preview(arguments.dropFirst(index + 1).first ?? "open"); detent = .large
            return
        }
        #endif
        guard let api else { return }
        do {
            campaign = try InviteCampaign(await api.request(InviteCampaign.path, method: "POST", body: .object(["action": .string("status")])),
                                          origin: api.configuration.origin)
            unavailable = false; missing = false; detent = .large
        } catch let failure as NodeFailure where failure.status == 404 {
            // This server has no invitation campaign.
            unavailable = false; missing = true
        } catch is CancellationError {
        } catch { unavailable = campaign == nil }
    }

    private func claim() async {
        guard let api, !claiming else { return }
        guard let code = InviteCampaign.code(typedCode) else { claimMessage = InviteCampaign.refusal("INVITE_CODE_INVALID"); return }
        claiming = true; claimMessage = ""
        defer { claiming = false }
        do {
            _ = try await api.request(InviteCampaign.path, method: "POST", body: .object(["action": .string("claim"), "code": .string(code)]))
            claimMessage = "Invitation accepted"
        } catch let failure as NodeFailure { claimMessage = InviteCampaign.refusal(failure.code) }
        catch { claimMessage = InviteCampaign.refusal("") }
        UIAccessibility.post(notification: .announcement, argument: t(claimMessage))
        await load()
    }

    /// Credits and Pro months already received, with the dates of the month in use.
    private func received(_ rewards: InviteRewards) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(t("My rewards")).font(.system(size: 15, weight: .semibold))
            fact(t("Credits received"), rewards.credits.formatted())
            fact(t("Saved Pro months"), rewards.saved.formatted())
            if rewards.partialDays > 0 {
                small(AuthCopy.format("One of them has %@ days left.", language: language, rewards.partialDays.formatted()))
            }
            if let running = rewards.running {
                fact(t("Pro month in use"), "")
                HStack(spacing: 12) {
                    date(t("Starts"), running.lowerBound)
                    Spacer(minLength: 8)
                    Image(systemName: "arrow.right").font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary).accessibilityHidden(true)
                    Spacer(minLength: 8)
                    date(t("Ends"), running.upperBound)
                }.padding(.horizontal, 14).padding(.vertical, 10)
                    .background(TerminalTheme.selection, in: RoundedRectangle(cornerRadius: 14))
            }
            if let note = rewards.note(language: language) { small(note) }
        }.padding(18).frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 20))
            .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(TerminalTheme.border, lineWidth: 0.8))
            .accessibilityElement(children: .combine).accessibilityIdentifier("invite.rewards")
    }
    private func fact(_ title: String, _ value: String) -> some View {
        HStack {
            Text(title).font(.system(size: 15))
            Spacer(minLength: 8)
            Text(value).font(.system(size: 17, weight: .semibold)).monospacedDigit()
        }
    }
    private func date(_ title: String, _ date: Date) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).font(.system(size: 12)).foregroundStyle(TerminalTheme.secondary)
            Text(InviteRewards.day(date, language)).font(.system(size: 15, weight: .medium))
        }
    }
    private func small(_ text: String) -> some View {
        Text(text).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary).fixedSize(horizontal: false, vertical: true)
    }

    private func progress(_ campaign: InviteCampaign) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            if let notice = campaign.notice {
                Text(t(notice)).font(.system(size: 15, weight: .medium)).fixedSize(horizontal: false, vertical: true)
                if let date = campaign.nextOpens, campaign.state != "today_full" {
                    Text(AuthCopy.format("Expected to open again on %@", language: language,
                                         InviteRewards.day(date, language)))
                        .font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                }
            }
            row(t("Friends joined"), "\(campaign.used) / \(campaign.places)", campaign.used, campaign.places)
            row(t("Friends really using GuDuu"), "\(campaign.active) / \(campaign.unlockAt)", campaign.active, campaign.unlockAt)
            Text(t(campaign.publicOpen ? "Your public link is open. You can post it anywhere."
                   : "A friend counts after using GuDuu on 3 different days within 7 days. At 3 friends, your link opens to everyone."))
                .font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary).fixedSize(horizontal: false, vertical: true)
            small(AuthCopy.format(campaign.rewards.paying ? "Each friend gets %@ credits, and so do you once they are really using GuDuu."
                                  : "Each friend gets %@ credits, and so do you once they are really using GuDuu. Credits are added when GuDuu officially launches.",
                                  language: language, campaign.friendCredits.formatted()))
            if campaign.rewards.paying {
                small(t("When a friend subscribes, you both get a Pro month on your GuDuu account 14 days after they pay."))
            }
        }.padding(18).frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 20))
            .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(TerminalTheme.border, lineWidth: 0.8))
            .accessibilityElement(children: .combine).accessibilityIdentifier("invite.progress")
    }
    private func row(_ title: String, _ value: String, _ done: Int, _ total: Int) -> some View {
        VStack(spacing: 6) {
            HStack {
                Text(title).font(.system(size: 15))
                Spacer(minLength: 8)
                Text(value).font(.system(size: 15, weight: .semibold)).monospacedDigit()
            }
            ProgressView(value: Double(min(done, total)), total: Double(max(1, total))).tint(TerminalTheme.accent).accessibilityHidden(true)
        }
    }

    private var codeEntry: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(t("Did a friend invite you?")).font(.system(size: 15, weight: .medium))
            HStack(spacing: 10) {
                TextField(t("Paste their code or link"), text: $typedCode)
                    .textInputAutocapitalization(.characters).autocorrectionDisabled().submitLabel(.done)
                    .onSubmit { Task { await claim() } }.accessibilityIdentifier("invite.code")
                Button { Task { await claim() } } label: { Text(t("Accept")).font(.system(size: 15, weight: .semibold)).foregroundStyle(TerminalTheme.accent) }
                    .buttonStyle(.plain).disabled(claiming || typedCode.isEmpty).accessibilityIdentifier("invite.accept")
            }.padding(.horizontal, 16).padding(.vertical, 12)
                .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(TerminalTheme.border, lineWidth: 0.8))
            if !claimMessage.isEmpty {
                Text(t(claimMessage)).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private var title: some View {
        Text(t("Invite friends")).font(.system(size: 18, weight: .semibold)).frame(maxWidth: .infinity)
            .overlay(alignment: .trailing) {
                Button { dismiss() } label: { TerminalControlIcon(symbol: "xmark") }
                    .buttonStyle(TerminalControlStyle()).dawnCircle()
                    .accessibilityLabel(HomeCopy.text("Close", language: language)).accessibilityIdentifier("invite.close")
            }.padding(.horizontal, 20).padding(.top, 24).padding(.bottom, 8)
    }

    private func copyRow(_ title: String, _ shown: String, copying value: String, as kind: String) -> some View {
        Button { copy(value, as: kind) } label: {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                    Text(shown).font(.system(size: 20, weight: .semibold, design: .monospaced)).lineLimit(1).minimumScaleFactor(0.7)
                }
                Spacer(minLength: 8)
                Label(t(copied == kind ? "Copied" : "Copy"), systemImage: copied == kind ? "checkmark" : "doc.on.doc")
                    .font(.system(size: 14, weight: .medium)).foregroundStyle(TerminalTheme.accent)
            }.padding(.horizontal, 18).padding(.vertical, 14).contentShape(Rectangle())
                .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 20))
                .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(TerminalTheme.border, lineWidth: 0.8))
        }.buttonStyle(.plain).accessibilityIdentifier("invite." + kind)
    }

    /// Every social app in one row that slides sideways. Those that work now come first.
    private var social: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(alignment: .top, spacing: 12) { socialPlaces }
        }.contentMargins(.horizontal, 24, for: .scrollContent).padding(.horizontal, -24).accessibilityIdentifier("invite.social")
    }
    @ViewBuilder private var socialPlaces: some View {
        let postable = campaign?.postable == true
        let everyone = campaign == nil && (!Duet.desk || campaignless) ? [] : InvitePlace.everyone
        ForEach(postable ? everyone + InvitePlace.friends : InvitePlace.friends + everyone, id: \.self) { item in
            let ready = postable || InvitePlace.friends.contains(item)
            place(item).disabled(!ready).opacity(ready ? 1 : 0.35)
        }
    }
    private var destinations: some View {
        HStack(alignment: .top, spacing: 12) { shareActions }.frame(maxWidth: .infinity, alignment: .leading)
    }
    @ViewBuilder private var shareActions: some View {
        destination(t("Share"), "square.and.arrow.up") { GuDuuShare.present([invitation.text]) }
        destination(t(copied == "text" ? "Copied" : "Copy"), copied == "text" ? "checkmark" : "link") { copy(invitation.text, as: "text") }
        if !number.isEmpty { destination(t("QR code"), "qrcode") { showCode = true } }
    }
    private func place(_ place: InvitePlace) -> some View {
        destination(t(place.name), id: place.rawValue, mark: { place.mark }) { if let url = invitation.url(place) { openURL(url) } }
    }
    private func destination(_ title: String, _ symbol: String, action: @escaping () -> Void) -> some View {
        destination(title, id: symbol, mark: { Image(systemName: symbol).font(.system(size: 20)) }, action: action)
    }
    private func destination<Mark: View>(_ title: String, id: String, @ViewBuilder mark: () -> Mark, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(spacing: 8) {
                mark().frame(width: 52, height: 52).background(TerminalTheme.selection, in: Circle()).accessibilityHidden(true)
                Text(title).font(.system(size: 12)).lineLimit(1).minimumScaleFactor(0.8)
            }.frame(width: 64).contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityIdentifier("invite." + id)
    }
    private func copy(_ value: String, as kind: String) {
        UIPasteboard.general.string = value
        copied = kind
        UIAccessibility.post(notification: .announcement, argument: t("Copied"))
    }
}

/// iPad and Mac show a window instead of a full-height sheet; tall enough to need no scrolling.
struct FittedWindow: ViewModifier {
    let width: CGFloat
    let height: CGFloat
    var active = true
    /// In dark mode the page behind has the same colour, so the window is drawn slightly lighter.
    private static let lift = Color(uiColor: UIColor { UIColor(white: 1, alpha: $0.userInterfaceStyle == .dark && Duet.desk ? 0.06 : 0) })
    func body(content: Content) -> some View {
        if #available(iOS 18.0, *), active {
            content.frame(idealWidth: width, idealHeight: height).presentationSizing(.fitted)
                .background(SheetSize(size: CGSize(width: width, height: height)))
                .overlay(Self.lift.ignoresSafeArea().allowsHitTesting(false))
        } else { content }
    }
}

/// SwiftUI measures a fitted window only when it opens; this one grows once the invitation has loaded.
private struct SheetSize: UIViewRepresentable {
    let size: CGSize
    func makeUIView(context: Context) -> UIView { UIView() }
    func updateUIView(_ view: UIView, context: Context) {
        DispatchQueue.main.async {
            var next: UIResponder? = view
            while let current = next {
                if let controller = current as? UIViewController, controller.parent == nil {
                    // Never taller than the page behind it; what does not fit then scrolls.
                    if let page = controller.presentingViewController?.view.bounds.height {
                        let fitting = CGSize(width: size.width, height: min(size.height, page - 80))
                        if controller.preferredContentSize != fitting { controller.preferredContentSize = fitting }
                    }
                    return
                }
                next = current.next
            }
        }
    }
}

#if DEBUG
extension InviteCampaign {
    static var previewNumber: String { ProcessInfo.processInfo.arguments.contains("--invite-campaign") ? "66688" : "" }
    /// `rewards`: a Pro month in use and one waiting. `saved`: a paid plan is running.
    static func preview(_ state: String) -> InviteCampaign? {
        let day = 86400.0, start = 1_801_526_400.0
        let months: [String: NodeJSON] = switch state {
        case "rewards": ["saved": .number(1), "running": .object(["starts": .number(start), "ends": .number(start + 28 * day)])]
        case "saved": ["saved": .number(2), "partial_days": .number(12), "plan": .object(["ends": .number(start + 9 * day), "renews": .bool(true)])]
        default: [:]
        }
        let state = months.isEmpty ? state : "public"
        return try? InviteCampaign(.object([
            "state": .string(state == "public" ? "open" : state), "code": .string(state == "public" ? "66688" : "66688-K7Q2"),
            "link": .string(shortSite + (state == "public" ? "66688" : "66688-K7Q2")),
            "cards": .number(5), "cards_used": .number(state == "public" ? 5 : 2), "active": .number(state == "public" ? 3 : 1),
            "unlock_at": .number(3), "public_open": .bool(state == "public"),
            "rewards": .object(["friend": .number(1000), "card": .number(1000), "paid_out": .bool(!months.isEmpty),
                                "received_credits": .number(months.isEmpty ? 0 : 3000), "pro_months": .object(months)]),
            "next_opens": state == "paused" ? .number(1_798_600_000) : .null
        ]), origin: AuthConfiguration.production.origin)
    }
}
#else
extension InviteCampaign { static let previewNumber = "" }
#endif
