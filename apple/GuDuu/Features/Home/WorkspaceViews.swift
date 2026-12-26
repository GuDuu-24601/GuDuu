// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import Network
import UIKit
import CryptoKit
import QuickLook
import QuickLookThumbnailing
import UniformTypeIdentifiers
import PhotosUI
import CoreTransferable
import VisionKit
import AVFoundation
import AVKit
import CoreImage

struct HomeWorkspaceForm: View {
    let model: HomeModel
    let joining: Bool
    let onComplete: (String) -> Void
    var editingID: String? = nil
    @State private var original: HomeRoom?
    @State private var existingImage = false
    @State private var input = ""
    @State private var badgeMode = "icon"
    @State private var badgeSymbol = "rectangle.3.group"
    @State private var badgeText = ""
    @State private var badgeImage: Data?
    @State private var badgePhoto: PhotosPickerItem?
    @State private var importingBadge = false
    @State private var loadingBadge = false
    @State private var preview: NodeJSON = .null
    @State private var busy = false
    @State private var error: String?
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    /// Progress and errors sit next to the button that caused them.
    @ViewBuilder private var outcome: some View {
        if busy || model.socialBusy { TerminalLoading() }
        if let message = error ?? model.socialError { Text(SocialCopy.text(message, language: language)).font(.footnote).foregroundStyle(TerminalTheme.error) }
    }
    var body: some View {
        let photoLabel = AuthCopy.interface("Choose photo", language: language)
        ScrollView {
            VStack(alignment:.leading,spacing:24) {
                WorkspaceFormIntro(symbol:joining ? "person.2" : "rectangle.3.group", text:AuthCopy.interface(joining ? "Join your team in a shared workspace." : "A shared space for a team or project.", language: language))
                VStack(alignment:.leading,spacing:8) {
                    WorkspaceFieldLabel(title:AuthCopy.interface(joining ? "Invitation code" : "Workspace name", language: language), detail:joining ? "" : "\(input.count)/80")
                    TextField(AuthCopy.interface(joining ? "Paste your invitation code" : "e.g. Design team", language: language),text:$input)
                        .textInputAutocapitalization(.never).autocorrectionDisabled().padding(16)
                        .background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12))
                        .disabled(busy || model.socialBusy).onChange(of:input) { preview = .null; error = nil }
                    Text(AuthCopy.interface(joining ? "Preview the workspace before requesting access." : "Channels and members are organized within this workspace.", language: language))
                        .font(.system(size:13)).foregroundStyle(.secondary).padding(.top,4)
                }
                if !joining {
                    VStack(alignment:.leading,spacing:16) {
                        WorkspaceFieldLabel(title:AuthCopy.interface("Workspace badge", language: language))
                        GuDuuSegmented(AuthCopy.interface("Badge type", language: language), selection: $badgeMode, options: [
                            ("icon", AuthCopy.interface("inline.WorkspaceViews.Icon", language: language)), ("text", AuthCopy.interface("Text", language: language)), ("image", AuthCopy.interface("Image", language: language))])
                        if badgeMode == "icon" {
                            LazyVGrid(columns:Array(repeating:GridItem(.flexible()),count:4),spacing:12) {
                                ForEach(WorkspaceBadge.symbols,id:\.self) { symbol in
                                    Button { badgeSymbol = symbol } label: {
                                        Image(systemName:symbol).font(.system(size:21)).frame(width:44,height:44)
                                            .background(badgeSymbol == symbol ? TerminalTheme.button.opacity(0.35) : TerminalTheme.panel,in:Circle())
                                            .overlay(Circle().stroke(badgeSymbol == symbol ? TerminalTheme.accent : .clear,lineWidth:1.5))
                                    }.buttonStyle(.plain).accessibilityLabel(symbol)
                                        .accessibilityAddTraits(badgeSymbol == symbol ? .isSelected : [])
                                }
                            }
                        } else if badgeMode == "image" {
                            HStack(spacing:20) {
                                Group {
                                    if let badgeImage, let image = UIImage(data:badgeImage) {
                                        Image(uiImage:image).resizable().scaledToFill()
                                    } else if existingImage, let original {
                                        WorkspaceAvatar(model:model,room:original).scaleEffect(2)
                                    } else {
                                        Image(systemName:"photo").font(.system(size:26)).frame(maxWidth:.infinity,maxHeight:.infinity)
                                    }
                                }.frame(width:80,height:80).background(TerminalTheme.panel).clipShape(Circle())
                                VStack(alignment:.leading,spacing:12) {
                                    PhotosPicker(selection:$badgePhoto,matching:.images) {
                                        Label(photoLabel,systemImage:"photo")
                                    }
                                    Button { importingBadge = true } label: {
                                        Label(AuthCopy.interface("Choose file", language: language),systemImage:"folder")
                                    }
                                    if badgeImage != nil || existingImage {
                                        Button(AuthCopy.interface("Remove image", language: language)) { badgeImage = nil; badgePhoto = nil; existingImage = false; badgeMode = "icon" }
                                    }
                                }.font(.system(size:14))
                            }
                            if loadingBadge { TerminalLoading() }
                            Text(AuthCopy.interface("Images are center-cropped in the circle and uploaded when saved.", language: language))
                                .font(.system(size:12)).foregroundStyle(.secondary)
                        } else {
                            TextField(AuthCopy.interface("inline.WorkspaceViews.Enter 1–4 characters", language: language),text:$badgeText)
                                .padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12))
                                .onChange(of:badgeText) { badgeText = String(badgeText.prefix(4)) }
                        }
                        Text(AuthCopy.interface("The badge appears inside the circle; the workspace name appears below.", language: language))
                            .font(.system(size:13)).foregroundStyle(.secondary)
                    }.disabled(model.socialBusy)
                }
                if joining {
                    Button { Task { await apply(false) } } label: { Text(AuthCopy.interface("Preview workspace", language: language)).frame(maxWidth:.infinity,minHeight:24) }
                        .buttonStyle(TerminalActionStyle(primary:true)).disabled(busy || input.isEmpty)
                    outcome
                    if preview != .null {
                        VStack(alignment:.leading,spacing:16) {
                            Text(preview["name"].text).font(.system(size:18,weight:.semibold))
                            if !preview["application"]["status"].text.isEmpty {
                                Label(status(preview["application"]["status"].text),systemImage:"clock").font(.subheadline).foregroundStyle(.secondary)
                                Button(AuthCopy.interface("Refresh application", language: language)) { Task { await apply(false); await model.sync(force:true) } }.buttonStyle(TerminalActionStyle())
                            } else {
                                Text(AuthCopy.interface("You will receive an invitation after approval.", language: language)).font(.subheadline).foregroundStyle(.secondary)
                                Button(AuthCopy.interface("Request to join", language: language)) { Task { await apply(true) } }.buttonStyle(TerminalActionStyle(primary:true)).disabled(busy || preview["available"] != .bool(true))
                            }
                        }.padding(20).frame(maxWidth:.infinity,alignment:.leading).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:16))
                    }
                    VStack(alignment:.leading,spacing:12) {
                        HStack {
                            Text(AuthCopy.interface("Invitations", language: language)).font(.system(size:17,weight:.semibold))
                            Spacer()
                            Button { Task { await model.sync(force:true) } } label: { TerminalControlIcon(symbol:"arrow.clockwise") }
                                .buttonStyle(TerminalControlStyle()).accessibilityLabel(AuthCopy.interface("Refresh invitations", language: language))
                        }
                        if model.workspaceInvitations.isEmpty {
                            HStack(spacing:12) {
                                Image(systemName:"tray").font(.system(size:20)).foregroundStyle(.secondary)
                                Text(AuthCopy.interface("No invitations waiting", language: language)).font(.system(size:14)).foregroundStyle(.secondary)
                            }.frame(maxWidth:.infinity,alignment:.leading).padding(20).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:16))
                        }
                        ForEach(model.workspaceInvitations) { room in
                            HStack(spacing:12) {
                                Text(room.title(me:model.userID)).font(.system(size:16,weight:.medium))
                                Spacer()
                                Button(AuthCopy.interface("Accept", language: language)) { Task { if await model.acceptWorkspace(room.id) { onComplete(room.id) } } }.buttonStyle(TerminalActionStyle()).disabled(model.socialBusy)
                            }.padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:16))
                        }
                    }.padding(.top,8)
                }
                if !joining { outcome }
            }.padding(24).frame(maxWidth:.infinity,alignment:.leading)
        }.scrollDismissesKeyboard(.interactively)
            .background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .safeAreaInset(edge:.bottom,spacing:0) {
                if !joining {
                    Button { Task { await saveWorkspace() } } label: {
                        Text(AuthCopy.interface(editingID == nil ? "Create workspace" : "Save changes", language: language)).frame(maxWidth:.infinity,minHeight:24)
                    }.buttonStyle(TerminalActionStyle(primary:true)).disabled(model.socialBusy || input.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty || input.count > 80 || loadingBadge || (badgeMode == "image" && badgeImage == nil && !existingImage) || (badgeMode == "text" && badgeText.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty))
                        .padding(.horizontal,24).padding(.vertical,16).background(TerminalTheme.background)
                }
            }
            .modifier(AuthAppearance()).modifier(TerminalSheetNavigation(title:AuthCopy.interface(joining ? "Join workspace" : (editingID == nil ? "Create workspace" : "Edit workspace"), language: language),quiet:true))
            .presentationDetents([.large])
            .fileImporter(isPresented:$importingBadge,allowedContentTypes:[.image]) { result in
                do {
                    let url = try result.get()
                    let access = url.startAccessingSecurityScopedResource()
                    defer { if access { url.stopAccessingSecurityScopedResource() } }
                    let size = try url.resourceValues(forKeys:[.fileSizeKey]).fileSize ?? 0
                    guard size <= 20_000_000 else { throw AuthFailure.invalidResponse }
                    loadBadge(try Data(contentsOf:url))
                } catch { self.error = AuthCopy.interface("Cannot read image. Please choose another.", language: language) }
            }
            .onChange(of:badgePhoto) {
                Task { @MainActor in
                    loadingBadge = true
                    defer { loadingBadge = false }
                    do {
                        guard let data = try await badgePhoto?.loadTransferable(type:Data.self) else { return }
                        loadBadge(data)
                    } catch { self.error = AuthCopy.interface("Cannot read image. Please try again.", language: language) }
                }
            }
            .task {
                model.socialError = nil; await model.sync(force:true)
                if let editingID, original == nil, let room = model.rooms[editingID] {
                    original = room; input = room.title(me:model.userID)
                    let badge = room.content("co.guduu.workspace.badge")
                    badgeSymbol = WorkspaceBadge.symbols.contains(badge["symbol"].text) ? badge["symbol"].text : "rectangle.3.group"
                    badgeText = badge["text"].text
                    existingImage = !room.content("m.room.avatar")["url"].text.isEmpty
                    badgeMode = existingImage ? "image" : (badgeText.isEmpty ? "icon" : "text")
                }
            }
    }
    private func saveWorkspace() async {
        if let editingID, let original {
            if await model.updateWorkspace(editingID,title:input,badgeSymbol:badgeSymbol,
                badgeText:badgeMode == "text" ? badgeText : "",badgeImage:badgeMode == "image" ? badgeImage : nil,
                keepImage:badgeMode == "image" && existingImage,expected:original) { onComplete(editingID) }
        } else if editingID == nil, let id = await model.createWorkspace(input,badgeSymbol:badgeSymbol,badgeText:badgeMode == "text" ? badgeText : "",badgeImage:badgeMode == "image" ? badgeImage : nil) { onComplete(id) }
    }
    private func loadBadge(_ data: Data) {
        guard data.count <= 20_000_000,
              let source = CGImageSourceCreateWithData(data as CFData,nil),
              let thumbnail = CGImageSourceCreateThumbnailAtIndex(source,0,[
                kCGImageSourceCreateThumbnailFromImageAlways:true,
                kCGImageSourceCreateThumbnailWithTransform:true,
                kCGImageSourceThumbnailMaxPixelSize:512
              ] as CFDictionary),
              let encoded = UIImage(cgImage:thumbnail).jpegData(compressionQuality:0.85) else {
            error = AuthCopy.interface("Choose a valid image under 20 MB.", language: language)
            return
        }
        badgeImage = encoded; error = nil
    }
    private func status(_ value: String) -> String {
        ["pending":AuthCopy.interface("Pending approval", language: language),"inviting":AuthCopy.interface("inline.WorkspaceViews.Inviting", language: language),"invited":AuthCopy.interface("Invited", language: language),"rejected":AuthCopy.interface("Rejected", language: language),"uncertain":AuthCopy.interface("Unconfirmed", language: language)][value] ?? value
    }
    private func apply(_ submit: Bool) async {
        guard !busy else { return }; busy = true; error = nil; defer { busy = false }
        do { preview = try await model.workspaceApplication(code:input.trimmingCharacters(in:.whitespacesAndNewlines),submit:submit) }
        catch let failure as NodeFailure where !submit && [400, 404, 410].contains(failure.status) {
            self.error = AuthCopy.interface("This invitation code is not valid or has expired.", language: language)
        }
        catch where !submit { self.error = AuthCopy.interface("Could not look up this invitation. Try again.", language: language) }
        catch { self.error = AuthCopy.interface("Unable to confirm the result. Refresh before submitting again.", language: language) }
    }
}

struct WorkspaceFieldLabel: View {
    let title: String
    var detail = ""
    var body: some View {
        HStack {
            Text(title).font(.system(size:14,weight:.medium))
            Spacer()
            if !detail.isEmpty { Text(detail).font(.system(size:12)).monospacedDigit().foregroundStyle(.secondary) }
        }.foregroundStyle(TerminalTheme.ink)
    }
}

struct WorkspaceFormIntro: View {
    let symbol: String
    let text: String
    var body: some View {
        HStack(alignment:.center,spacing:16) {
            Image(systemName:symbol).font(.system(size:24,weight:.regular))
                .frame(width:56,height:56).background(TerminalTheme.accent.opacity(0.08),in:RoundedRectangle(cornerRadius:16))
                .foregroundStyle(TerminalTheme.accent)
            Text(text).font(.system(size:15)).foregroundStyle(TerminalTheme.ink.opacity(0.65)).fixedSize(horizontal:false,vertical:true)
        }.frame(maxWidth:.infinity,alignment:.leading).padding(.bottom,8)
    }
}

/// Uses the same personal-dialogue membership projection as the existing desktop.
struct MembershipRailButton: View {
    let model: HomeModel?
    let language: String
    var action: () -> Void
    private var data: NodeJSON { model?.ai ?? .null }
    private var projection: HomeMembershipRailSnapshot { HomeMembershipRailSnapshot(data) }
    private var tier: String { projection.tier }
    private var fraction: Double { projection.usedFraction ?? 0 }
    var body: some View {
        Button(action: action) {
            ZStack {
                RoundedRectangle(cornerRadius: 11).strokeBorder(TerminalTheme.ink.opacity(0.12), lineWidth: 2)
                RoundedRectangle(cornerRadius: 11).trim(from: 0, to: fraction)
                    .stroke(TerminalTheme.accent, style: StrokeStyle(lineWidth: 2, lineCap: .round)).padding(1)
                if tier.isEmpty { Image(systemName: "crown").font(.system(size: 21)) }
                else { Text(tier).font(.system(size: tier.count > 5 ? 8 : 11, weight: .semibold)).lineLimit(1) }
            }.frame(width: 46, height: 46).contentShape(RoundedRectangle(cornerRadius: 11))
        }.buttonStyle(.plain).foregroundStyle(TerminalTheme.ink)
            .accessibilityLabel(AuthCopy.interface("GuDuu membership", language: language))
            .accessibilityValue(projection.usedFraction.map { AuthCopy.format("Tokens used %@", language: language, $0.formatted(.percent.precision(.fractionLength(0)))) } ?? AuthCopy.interface("Token usage unavailable", language: language))
            .guduuHelp(AuthCopy.interface("Daily claim, membership & balances · ring shows tokens used", language: language), edge: .trailing)
            .accessibilityIdentifier("home.membership")
    }
}

struct HomeMembershipView: View {
    @State private var claimingDaily = false
    @State private var claimUnconfirmed = false
    @State private var purchasing = false
    @State private var buyingTokens = false
    let model: HomeModel?
    let language: String
    var embedded = false
    @Environment(\.dismiss) private var dismiss
    @State private var period = "current"
    @State private var status = "all"
    @State private var refreshing = false
    private var data: NodeJSON { model?.ai ?? .null }
    private var member: NodeJSON { balances.sandboxLedger ? .null : data["membership"] }
    var previewUsage: NodeJSON? = nil
    private var balances: AccountBalancePresentation { AccountBalancePresentation(usage: previewUsage ?? model?.appleSubscriptions.usage ?? .null, ai: data) }
    private func t(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        ["zh-Hant": zh, "en": en, "ja": ja, "ko": ko][language] ?? en
    }
    private func amount(_ value: NodeJSON) -> String {
        guard case .number(let n) = value, n.isFinite, n >= 0 else { return "—" }
        return n.formatted(.number.precision(.fractionLength(0...2)))
    }
    var body: some View {
        Group {
            if embedded { usageContent }
            else { NavigationStack { usageContent } }
        }.tint(TerminalTheme.accent).modifier(AuthAppearance())
            .task {
                await model?.appleSubscriptions.load()
                while !Task.isCancelled {
                    do { try await Task.sleep(for: .seconds(5)) } catch { return }
                    await model?.appleSubscriptions.load(refreshProducts: false)
                }
            }
    }
    private var usageContent: some View {
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    HStack {
                        Text(AuthCopy.interface("Your plan, allowance and usage", language: language)).foregroundStyle(.secondary)
                        Spacer()
                        Button { Task { refreshing = true; await model?.refreshAI(); await model?.appleSubscriptions.load(); claimUnconfirmed = false; refreshing = false } } label: { Image(systemName: "arrow.clockwise") }
                            .disabled(refreshing || model == nil).accessibilityLabel(AuthCopy.text("Refresh", language: language))
                    }.font(.subheadline)

                    Group {
                        let free = balances.daily
                        VStack(alignment: .leading, spacing: 12) {
                            Text(AuthCopy.interface("Daily claim", language: language)).font(.headline)
                            section(AuthCopy.interface("Free balance", language: language), value: balances.free, balanceCap: free["rules"]["balance_cap"])
                            VStack(alignment: .leading, spacing: 8) {
                                LabeledContent(AuthCopy.interface("Free balance cap", language: language), value: AuthCopy.format("%@ credits", language: language, amount(free["rules"]["balance_cap"])))
                                    .accessibilityIdentifier("settings.freeBalanceCap")
                                LabeledContent(AuthCopy.interface("Daily claim maximum", language: language), value: AuthCopy.format("%@ credits", language: language, amount(free["rules"]["daily_claim"])))
                                    .accessibilityIdentifier("settings.dailyClaimMaximum")
                            }.font(.subheadline.weight(.medium))
                            Text(AuthCopy.interface("Free credits carry over. Claims only fill the remaining capacity; lowering the cap does not remove existing credits.", language: language)).font(.footnote).foregroundStyle(.secondary)
                            Text(AuthCopy.interface("One claim per account each day across iPhone, iPad and Mac. Resets at 00:00 UTC.", language: language)).font(.footnote).foregroundStyle(.secondary)
                            Button {
                                Task {
                                    claimingDaily = true; claimUnconfirmed = false
                                    let confirmed = await model?.claimDailyAllowance() ?? false
                                    claimUnconfirmed = !confirmed; claimingDaily = false
                                }
                            } label: {
                                Text(claimingDaily ? AuthCopy.interface("Claiming…", language: language) : free["claimed_today"].flag ? AuthCopy.interface("Claimed today", language: language) : !free["claims_enabled"].flag ? AuthCopy.interface("Currently unavailable", language: language) : free["claimable"].number <= 0 ? AuthCopy.interface("Balance cap reached", language: language) : AuthCopy.interface("Claim ", language: language) + AuthCopy.format("%@ credits", language: language, amount(free["claimable"])))
                                    .frame(maxWidth: .infinity).padding(14)
                                    .background(balances.canClaim && model != nil ? TerminalTheme.button : TerminalTheme.ink.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
                                    .foregroundStyle(balances.canClaim && model != nil ? TerminalTheme.buttonInk : TerminalTheme.ink)
                            }.buttonStyle(.plain)
                                .disabled(claimingDaily || model?.claimingDailyAllowance == true || refreshing || claimUnconfirmed || model?.aiError != nil || model?.appleSubscriptions.usageReadFailed == true || model == nil || !balances.canClaim)
                                .accessibilityIdentifier("settings.dailyClaim")
                            if free["claimed_today"].flag, case .number = free["claimed_amount"] {
                                LabeledContent(AuthCopy.interface("Received today", language: language), value: AuthCopy.format("%@ credits", language: language, amount(free["claimed_amount"])))
                                    .font(.footnote)
                            }
                            if !free["claims_enabled"].flag {
                                Text(free["reason"].text == "member" ? AuthCopy.interface("Free claims do not apply to this membership. Existing plan credits are unchanged.", language: language) : AuthCopy.interface("Daily claims are currently unavailable. Existing balances are retained.", language: language)).font(.footnote).foregroundStyle(.secondary)
                            }
                            if claimUnconfirmed {
                                Text(AuthCopy.interface("Claim result unconfirmed. Refresh to check.", language: language)).font(.footnote).foregroundStyle(TerminalTheme.error)
                            }
                        }
                    }

                    if model?.appleSubscriptions.usage["operator_entitlements"].items.contains(where: { $0["kind"].text == "founder" && $0["status"].text == "active" }) == true {
                        Label(AuthCopy.interface("Founder · Operator granted", language: language), systemImage: "checkmark.seal")
                            .font(.subheadline).accessibilityIdentifier("membership.founderGrant")
                    }

                    if let profile = model?.appleSubscriptions.productProfile {
                        ForEach(["support_url", "privacy_url", "terms_url"], id: \.self) { key in
                            if let url = URL(string: profile[key].text), url.scheme == "https", url.host != nil {
                                Link(key == "support_url" ? AuthCopy.interface("Contact support", language: language) : key == "privacy_url" ? AuthCopy.interface("Privacy policy", language: language) : AuthCopy.interface("Terms of service", language: language), destination: url)
                            }
                        }
                    }

                    if model?.appleSubscriptions.usageReadFailed == true {
                        Text(AuthCopy.interface("Usage update failed. Showing last confirmed values.", language: language)).font(.footnote).foregroundStyle(.secondary)
                    }
                    if let store = model?.appleSubscriptions, store.sandbox {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(AuthCopy.interface("Apple sandbox purchases", language: language)).font(.headline)
                            if let offer = store.offers.first(where: { $0.id == store.subscription["product_id"].text }), !store.testflightOnce {
                                Text(offer.name).font(.headline)
                            }
                            if store.sandboxUsage["spending_enabled"].flag {
                                section(AuthCopy.interface("Test membership usage", language: language), value: store.sandboxUsage["plan"])
                            }
                        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
                            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    }
                    if model?.appleSubscriptions.sandbox == true && model?.appleSubscriptions.testflightOnce != true {
                        Text(AuthCopy.interface("Production account usage", language: language)).font(.headline)
                    }
                    HomeSubscriptionDetails(value: balances.subscription, stale: model?.aiError != nil, language: language)
                    if member != .null {
                        if case .number = member["monthlyPrice"] {
                            Text("$" + amount(member["monthlyPrice"]) + (member["lifetime"].flag ? AuthCopy.interface(" / once", language: language) : AuthCopy.interface(" / month", language: language))).font(.title2)
                        }
                        if case .number = member["monthlyCredits"] {
                            Text(AuthCopy.interface("Monthly credits: ", language: language) + amount(member["monthlyCredits"]))
                        }
                        if !member["renewalDate"].text.isEmpty { Text(AuthCopy.interface("Renewal / allowance update: ", language: language) + member["renewalDate"].text).font(.footnote).foregroundStyle(.secondary) }
                        if !member["resetDate"].text.isEmpty {
                            Text(AuthCopy.interface("Next reset: ", language: language) + member["resetDate"].text).font(.footnote).foregroundStyle(.secondary)
                        }
                        if !member["giftExpiresAt"].text.isEmpty { Text(member["giftExpiresAt"].text).font(.footnote).foregroundStyle(.secondary) }
                        if case .number = member["totalAvailable"] {
                            Text(AuthCopy.interface("Total available: ", language: language) + AuthCopy.format("%@ credits", language: language, amount(member["totalAvailable"]))).font(.headline)
                        }
                    }
                    if balances.plan["limit"].number > 0 {
                        section(AuthCopy.interface("Subscription credits this period", language: language), value: balances.plan)
                    }
                    if balances.purchased != .null {
                        section(AuthCopy.interface("Purchased credits · No expiry", language: language), value: balances.purchased)
                    }
                    if let model {
                        Button { buyingTokens = true } label: {
                            HStack(spacing: 12) {
                                Label(AuthCopy.interface("Buy credits", language: language), systemImage: "plus.circle")
                                Spacer()
                                Image(systemName: "chevron.right")
                            }.padding(18).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                        }
                            .fullScreenCover(isPresented: $buyingTokens) { AppleTopUpView(store: model.appleSubscriptions, language: language) }
                    }
                    if balances.gifts != .null {
                        section(AuthCopy.interface("Gift credits", language: language), value: balances.gifts)
                    }
                    if let store = model?.appleSubscriptions, store.sandbox, store.purchasedCredits["limit"].number > 0 {
                        section(AuthCopy.interface("Sandbox purchased credits", language: language), value: store.purchasedCredits)
                    }
                    if let usage = model?.appleSubscriptions.usage, usage["development"] != .null {
                        section(AuthCopy.interface("Development tokens · Separate from production", language: language), value: usage["development"])
                    }
                    if member["calls"] != .null {
                        Text(AuthCopy.interface("Plan and gift usage", language: language)).font(.headline)
                        GuDuuSegmented(AuthCopy.interface("Period", language: language), selection: $period, options: [("current", AuthCopy.interface("This period", language: language)), ("previous", AuthCopy.interface("Previous period", language: language))])
                        GuDuuPicker(AuthCopy.interface("Status", language: language), selection: $status,
                                    options: [("all", AuthCopy.interface("All", language: language)), ("settled", AuthCopy.interface("Settled", language: language)), ("held", AuthCopy.interface("Processing", language: language)), ("unknown", AuthCopy.interface("Under review", language: language))], showsTitle: true)
                        let calls = member["calls"].items.filter { $0["period"].text == period && (status == "all" || $0["status"].text == status) }
                        if calls.isEmpty { Text(AuthCopy.interface("No matching records", language: language)).foregroundStyle(.secondary) }
                        ForEach(Array(calls.enumerated()), id: \.offset) { _, call in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(call["title"].text).font(.subheadline)
                                Text(call["time"].text).font(.caption).foregroundStyle(.secondary)
                                Text(AuthCopy.interface("Charged", language: language) + " " + amount(call["charged"]) + " · " + AuthCopy.interface("Reserved", language: language) + " " + amount(call["reserved"]))
                                    .font(.caption.monospaced())
                            }.frame(maxWidth: .infinity, alignment: .leading).padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                        }
                    }
                    if let model {
                        Button { purchasing = true } label: {
                            HStack {
                                Label(AuthCopy.interface("Upgrade membership", language: language), systemImage: "crown")
                                Spacer()
                                Image(systemName: "chevron.right")
                            }.padding(18).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                        }.disabled(!model.appleSubscriptions.available)
                            .accessibilityIdentifier("settings.appleSubscriptions")
                            .fullScreenCover(isPresented: $purchasing) {
                                AppleSubscriptionView(store: model.appleSubscriptions, language: language)
                            }
                    }

                }.frame(maxWidth: 800, alignment: .leading).frame(maxWidth: .infinity).padding(28)
            }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
                .guduuSheetBar(AuthCopy.interface("GuDuu membership", language: language), shown: !embedded) {
                    Button(AuthCopy.interface("Close", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
                } trailing: {
                    Button { Task { refreshing = true; await model?.refreshAI(); await model?.appleSubscriptions.load(); claimUnconfirmed = false; refreshing = false } } label: { Image(systemName: "arrow.clockwise") }.buttonStyle(GuDuuBarButtonStyle(role: .plain)).disabled(refreshing || model == nil)
                        .accessibilityLabel(AuthCopy.interface("Refresh", language: language))
                }
            .accessibilityIdentifier("membership.panel")
    }
    private func section(_ title: String, value: NodeJSON, balanceCap: NodeJSON? = nil) -> some View {
        let limit = balanceCap.map(validAmount) ?? (validAmount(value["limit"]) ?? validAmount(value["total"]))
        let available = validAmount(value["available"])
        let used = validAmount(value["used"])
        let held = validAmount(value["held"])
        let known = limit != nil && available != nil && used != nil && held != nil
        let total = max(limit ?? 0, 1)
        let availableFraction = min(1, (available ?? 0) / total)
        let heldFraction = min(1 - availableFraction, (held ?? 0) / total)
        return VStack(alignment: .leading, spacing: 20) {
            HStack {
                Text(title).font(.system(size: 15, weight: .medium))
                Spacer()
                if known, let limit {
                    Text((balanceCap == nil ? AuthCopy.interface("Total ", language: language) : AuthCopy.interface("Cap ", language: language)) + limit.formatted(.number.precision(.fractionLength(0...2))))
                        .font(.system(size: 12)).foregroundStyle(.secondary).monospacedDigit()
                }
            }
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(amount(value["available"])).font(Dawn.active ? Dawn.figure : .system(size: 32, weight: .medium)).monospacedDigit().lineLimit(1).minimumScaleFactor(0.55).layoutPriority(1)
                Text(value["unit"].text == "tokens" ? AuthCopy.interface("tokens available", language: language) : AuthCopy.interface("credits available", language: language))
                    .font(.system(size: 13)).foregroundStyle(.secondary)
                Spacer()
                if known, let limit, limit > 0, let available {
                    Text(min(100, max(0, available / limit * 100)).formatted(.number.precision(.fractionLength(0))) + "%")
                        .font(.system(size: 14, weight: .medium)).monospacedDigit().foregroundStyle(TerminalTheme.accent)
                }
            }
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Capsule().fill(TerminalTheme.ink.opacity(0.07))
                    if known {
                        HStack(spacing: 0) {
                            Rectangle().fill(TerminalTheme.accent).frame(width: geometry.size.width * availableFraction)
                            Rectangle().fill(TerminalTheme.accent.opacity(0.3)).frame(width: geometry.size.width * heldFraction)
                            Spacer(minLength: 0)
                        }.clipShape(Capsule())
                    }
                }
            }.frame(height: 8).accessibilityLabel(title)
                .accessibilityValue(known ? AuthCopy.interface("Available ", language: language) + amount(value["available"]) : AuthCopy.interface("Usage unavailable", language: language))
            HStack(alignment: .top, spacing: 16) {
                metric(balanceCap == nil ? AuthCopy.interface("Used", language: language) : AuthCopy.interface("Lifetime used", language: language), value: value["used"], color: TerminalTheme.ink.opacity(0.15))
                metric(AuthCopy.interface("inline.WorkspaceViews.Pending", language: language), value: value["held"], color: TerminalTheme.accent.opacity(0.3))
                metric(AuthCopy.interface("Remaining", language: language), value: value["available"], color: TerminalTheme.accent)
            }
            if !known {
                Text(AuthCopy.interface("Usage is unavailable. Refresh when connected.", language: language))
                    .font(.system(size: 12)).foregroundStyle(.secondary)
            }
        }.padding(24).frame(maxWidth: .infinity, alignment: .leading)
            .dawnCard(legacyRadius: 16)
            .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(TerminalTheme.ink.opacity(Dawn.active ? 0 : 0.06), lineWidth: 1))
    }
    private func validAmount(_ value: NodeJSON) -> Double? {
        guard case .number(let number) = value, number.isFinite, number >= 0 else { return nil }
        return number
    }
    private func metric(_ title: String, value: NodeJSON, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Circle().fill(color).frame(width: 6, height: 6)
                Text(title).font(.system(size: 12)).foregroundStyle(.secondary)
            }
            Text(amount(value)).font(Dawn.active ? Dawn.reader : .system(size: 15, weight: .medium)).monospacedDigit()
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}
