// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import Observation
import StoreKit
import SwiftUI

/// Transactions stay unfinished until this node acknowledges the signed receipt.
/// StoreKit keeps the recovery queue; no receipt or Apple identity is put in defaults.
@MainActor @Observable
final class AppleSubscriptions {
    struct Offer: Identifiable {
        let product: Product
        let name: String
        let credits: Int
        var id: String { product.id }
    }
    var offers: [Offer] = []
    var topupOffers: [Offer] = []
    var xOffer: Offer?
    var xAvailable = false
    var topupsAvailable = false
    var purchasedCredits: NodeJSON = .null
    var usage: NodeJSON = .null
    var productProfile: NodeJSON = .null
    private var commerceRevision = ""
    var usageReadFailed = false
    var available = false
    var busy = false
    var notice = ""
    var sandbox = false
    var subscription: NodeJSON = .null
    var syncedTransactionID = ""
    var sandboxPlanCredits: Int?
    var testflightOnce: Bool { sandbox && sandboxUsage["one_time"].flag }
    var testflightClaimed: Bool { testflightOnce && sandboxUsage["claimed"].flag }
    var sandboxUsage: NodeJSON = .null
    private var accountToken: UUID?
    private var allowedIDs: Set<String> = []
    private weak var home: HomeModel?
    private var listener: Task<Void, Never>?
    @ObservationIgnored var fetchProducts: (Set<String>) async throws -> [Product] = { try await Product.products(for: $0) }
    private var generation = UUID()

    #if DEBUG
    /// Dedicated acceptance builds consume a sanitized server projection only.
    /// No account, Keychain, StoreKit purchase or network connection is attached.
    static func extensionAcceptancePreview() -> AppleSubscriptions {
        let result = AppleSubscriptions()
        guard let path = ProcessInfo.processInfo.environment["GUDUU_EXTENSION_FIXTURE"],
              let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
              let value = try? JSONDecoder().decode(NodeJSON.self, from: data) else { return result }
        result.subscription = value["subscription"]
        result.sandbox = HomeSubscriptionSnapshot(result.subscription).sandbox
        result.usageReadFailed = value["stale"].flag
        return result
    }
    #endif

    func attach(_ model: HomeModel) {
        guard home !== model else { return }
        detach()
        home = model
        let current = generation
        listener = Task { [weak self] in
            for await result in StoreKit.Transaction.updates {
                guard let self, self.generation == current, !Task.isCancelled else { return }
                do { try await self.accept(result, model: model, generation: current) }
                catch { if self.generation == current { self.notice = "sync_pending" } }
            }
        }
        loadWhenReady()
    }

    private var requestedInitialCatalog = false
    func loadWhenReady() {
        guard !requestedInitialCatalog, home?.chatContract.allows("apple_subscription_catalog") == true else { return }
        requestedInitialCatalog = true
        let scope = generation
        Task { [weak self] in
            guard let self, self.generation == scope else { return }
            await self.load()
        }
    }

    func detach() {
        requestedInitialCatalog = false
        generation = UUID(); listener?.cancel(); listener = nil; home = nil
        accountToken = nil; xOffer = nil; xAvailable = false; offers = []; topupOffers = []; topupsAvailable = false; purchasedCredits = .null; allowedIDs = []; available = false
        productProfile = .null; commerceRevision = ""; subscription = .null; syncedTransactionID = ""; sandboxPlanCredits = nil; sandboxUsage = .null; usage = .null; usageReadFailed = false; notice = ""; busy = false
    }

    /// Transactions currently being sent to the server, so overlapping loads never sync twice.
    @ObservationIgnored private var reconciling: Set<UInt64> = []

    func load(refreshProducts: Bool = true) async {
        guard let home, home.chatContract.allows("apple_subscription_catalog") else { return }
        let current = generation
        var usageRead = false
        do {
            let catalog = try await home.api.ai(["action": .string("apple_subscription_catalog"), "revision": .string("")])
            guard generation == current else { return }
            let nextCommerceRevision = catalog["commerce_revision"].text
            let rulesChanged = nextCommerceRevision != commerceRevision
            productProfile = catalog["product_profile"]
            available = catalog["available"].flag
            sandbox = catalog["environment"].text == "Sandbox"
            subscription = catalog["subscription"]
            sandboxPlanCredits = nil
            if sandbox, subscription["status"].text == "active",
               let plan = catalog["products"].items.first(where: { $0["product_id"].text == subscription["product_id"].text }) {
                sandboxPlanCredits = Int(exactly: plan["credits"].number)
            }
            purchasedCredits = catalog["purchased_credits"]
            usage = catalog["usage"]; sandboxUsage = catalog["sandbox_usage"]; usageReadFailed = false; usageRead = true
            topupsAvailable = catalog["topups_available"].flag
            xAvailable = catalog["x_addon_available"].flag
            guard available, let token = UUID(uuidString: catalog["app_account_token"].text) else {
                offers = []; topupOffers = []; xOffer = nil; xAvailable = false; topupsAvailable = false; allowedIDs = []; accountToken = nil; return
            }
            if !refreshProducts && !rulesChanged { return }
            let plans = catalog["products"].items
            let packs = topupsAvailable ? catalog["topups"].items : []
            let ids = Set((plans + packs).map { $0["product_id"].text }).union(["co.guduu.mobile.xnews.monthly"])
            let products = try await fetchProducts(ids)
            guard generation == current else { return }
            accountToken = token; allowedIDs = ids; commerceRevision = nextCommerceRevision
            xOffer = products.first(where: { $0.id == "co.guduu.mobile.xnews.monthly" && $0.type == .autoRenewable }).map { Offer(product: $0, name: AuthCopy.interface("X · Accounts you follow", language: AuthCopy.language), credits: 0) }
            offers = plans.compactMap { plan in
                guard let product = products.first(where: { $0.id == plan["product_id"].text }),
                      product.type == .autoRenewable,
                      let credits = Int(exactly: plan["credits"].number), credits >= 0 else { return nil }
                return Offer(product: product, name: plan["name"].text, credits: credits)
            }
            topupOffers = packs.compactMap { pack in
                guard let product = products.first(where: { $0.id == pack["product_id"].text }), product.type == .consumable,
                      let credits = Int(exactly: pack["credits"].number), credits > 0 else { return nil }
                return Offer(product: product, name: AuthCopy.format("%@ credits", language: AuthCopy.language, credits.formatted()), credits: credits)
            }
            if offers.isEmpty { notice = "unavailable" }
            for await transaction in StoreKit.Transaction.unfinished {
                guard generation == current, !Task.isCancelled else { return }
                // Only reconcile this app's products and this node/account binding.
                if case .verified(let value) = transaction, ids.contains(value.productID), value.appAccountToken == token,
                   !reconciling.contains(value.id) {
                    // One unsynced transaction must not disable the whole store; keep it
                    // unfinished for the next reconciliation and tell the user not to rebuy.
                    reconciling.insert(value.id)
                    defer { reconciling.remove(value.id) }
                    do { try await accept(transaction, model: home, generation: current) }
                    catch { if generation == current { notice = "sync_pending" } }
                }
            }
        } catch {
            guard generation == current else { return }
            // An App Store product failure, or leaving the page, says nothing about server usage.
            if !usageRead, !Task.isCancelled { usageReadFailed = true }
            if refreshProducts { available = false; xAvailable = false; topupsAvailable = false; notice = "unavailable" }
        }
    }

    func purchase(_ offer: Offer) async {
        guard !busy, let home, let token = accountToken, available, allowedIDs.contains(offer.id) else { return }
        guard !testflightClaimed else { return }
        busy = true; notice = ""
        let current = generation
        defer { if generation == current { busy = false } }
        do {
            // Revalidate the session immediately before showing Apple's payment sheet.
            let catalog = try await home.api.ai(["action": .string("apple_subscription_catalog"), "revision": .string("")])
            guard generation == current, catalog["available"].flag,
                  UUID(uuidString: catalog["app_account_token"].text) == token else { return }
            guard !catalog["sandbox_usage"]["one_time"].flag || (!catalog["sandbox_usage"]["claimed"].flag && offer.id == "co.guduu.mobile.ultra.monthly") else { return }
            guard offer.id != "co.guduu.mobile.xnews.monthly" || catalog["x_addon_available"].flag else { return }
            guard offer.product.type != .consumable || catalog["topups_available"].flag else { return }
            let candidates = offer.product.type == .consumable ? catalog["topups"].items : catalog["products"].items
            guard candidates.contains(where: { $0["product_id"].text == offer.id && Int(exactly:$0["credits"].number) == offer.credits }) else {
                notice = "unavailable"; await load(); return
            }
            switch try await offer.product.purchase(options: [.appAccountToken(token)]) {
            case .success(let result): try await accept(result, model: home, generation: current)
            case .pending: notice = "pending"
            case .userCancelled: break
            @unknown default: notice = "sync_pending"
            }
        } catch { if generation == current { notice = "sync_pending" } }
    }

    func restore() async {
        guard !busy, let home, available else { return }
        busy = true; notice = ""
        let current = generation
        defer { if generation == current { busy = false } }
        do {
            try await AppStore.sync()
            var found = false
            for await result in StoreKit.Transaction.currentEntitlements {
                guard generation == current else { return }
                if case .verified(let value) = result, allowedIDs.contains(value.productID) {
                    guard value.appAccountToken == accountToken else { notice = "different_account"; continue }
                    try await accept(result, model: home, generation: current); found = true
                }
            }
            if !found && notice.isEmpty { notice = "nothing_to_restore" }
        } catch { if generation == current { notice = "sync_pending" } }
    }

    private func accept(_ result: VerificationResult<StoreKit.Transaction>, model: HomeModel, generation expected: UUID) async throws {
        guard generation == expected, home === model else { return }
        guard case .verified(let transaction) = result else { throw AuthFailure.invalidResponse }
        guard allowedIDs.contains(transaction.productID),
              let accountToken, transaction.appAccountToken == accountToken else { return }
        let response = try await model.api.ai([
            "action": .string("apple_subscription_sync"), "revision": .string(""),
            "signed_transaction": .string(result.jwsRepresentation)
        ])
        guard generation == expected, home === model,
              response["transaction_id"].text == String(transaction.id), response["acknowledged"].flag else {
            throw AuthFailure.invalidResponse
        }
        subscription = response["subscription"]
        purchasedCredits = response["purchased_credits"]
        sandbox = response["environment"].text == "Sandbox"
        await transaction.finish()
        await load(refreshProducts: false)
        guard generation == expected, home === model else { return }
        notice = "synced"
        syncedTransactionID = String(transaction.id)
        await model.refreshAI()
    }
}

struct AppleSubscriptionView: View {
    @Environment(\.scenePhase) private var scenePhase
    let store: AppleSubscriptions
    let language: String
    @Environment(\.dismiss) private var dismiss
    private var message: String {
        switch store.notice {
        case "synced": AuthCopy.interface("Subscription synced.", language: language)
        case "pending": AuthCopy.interface("Waiting for Apple payment approval. Your subscription will sync after approval.", language: language)
        case "sync_pending": AuthCopy.interface("Your purchase is being reconciled. Do not purchase again; restore purchases later.", language: language)
        case "different_account": AuthCopy.interface("This subscription belongs to another GuDuu account. Sign in to that account.", language: language)
        case "nothing_to_restore": AuthCopy.interface("No subscription to restore.", language: language)
        case "unavailable": AuthCopy.interface("Apple subscriptions are unavailable. Try again later.", language: language)
        default: ""
        }
    }
    @State private var buyingTokens = false
    @State private var selectedID = "co.guduu.mobile.pro.monthly"
    private var selected: AppleSubscriptions.Offer? {
        store.offers.first { $0.id == selectedID } ?? store.offers.first
    }
    private var currentSelection: Bool {
        store.testflightOnce ? store.testflightClaimed :
            store.subscription["status"].text == "active" && store.subscription["product_id"].text == selected?.id
    }
    private var secondary: Color { TerminalTheme.ink.opacity(0.58) }

    var body: some View {
        GeometryReader { geometry in
            let wide = geometry.size.width >= 900
            VStack(spacing: 0) {
                HStack(spacing: 12) {
                    Button { dismiss() } label: { TerminalControlIcon(symbol: "chevron.left") }
                        .accessibilityLabel(AuthCopy.interface("Back to settings", language: language))
                    Text(AuthCopy.interface("Membership", language: language)).font(.system(size: 16, weight: .medium))
                    Spacer()
                    Text(store.testflightOnce ? AuthCopy.interface("Apple sandbox", language: language) : AuthCopy.interface("Monthly", language: language)).font(.system(size: 12)).foregroundStyle(secondary)
                }.padding(.horizontal, 16).padding(.vertical, 8)
                Divider().overlay(TerminalTheme.ink.opacity(0.05))
                ScrollView {
                    VStack(alignment: .leading, spacing: 28) {
                        HStack(alignment: .center, spacing: 16) {
                            GuDuuTerminalMark(ink: TerminalTheme.ink, accent: TerminalTheme.accent)
                                .frame(width: 44, height: 44).accessibilityHidden(true)
                            VStack(alignment: .leading, spacing: 6) {
                                Text("GuDuu OS").font(.system(size: 24, weight: .medium))
                                Text(AuthCopy.interface("Your personal sovereign AI", language: language))
                                    .font(.system(size: 14)).foregroundStyle(secondary)
                            }
                        }.padding(.top, 8)
                        if !store.testflightOnce && store.subscription["status"].text == "active" {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(AuthCopy.format("Current plan · %@", language: language, store.offers.first { $0.id == store.subscription["product_id"].text }?.name ?? "GuDuu OS"))
                                    .font(.system(size: 13, weight: .medium)).foregroundStyle(TerminalTheme.accent)
                                if let end = HomeSubscriptionSnapshot(store.subscription).endsAt {
                                    Text(AuthCopy.format("Current period ends: %@", language: language, end.formatted(Date.FormatStyle(date: .abbreviated, time: .shortened, locale: Locale(identifier: language)))))
                                        .font(.system(size: 12)).foregroundStyle(secondary)
                                        .accessibilityIdentifier("subscription.period.end")
                                }
                                if store.usageReadFailed {
                                    Text(AuthCopy.interface("Disconnected · last confirmed information", language: language))
                                        .font(.system(size: 12)).foregroundStyle(TerminalTheme.error)
                                }
                                if store.subscription["cancel_at_period_end"].flag {
                                    Text(AuthCopy.interface("Renewal cancelled; access continues until this period ends", language: language))
                                        .font(.system(size: 12)).foregroundStyle(secondary)
                                }
                            }
                        }
                        VStack(alignment: .leading, spacing: 16) {
                            Text(AuthCopy.interface("Included in every plan", language: language)).font(.system(size: 13, weight: .medium)).foregroundStyle(secondary)
                            feature("bubble.left", AuthCopy.interface("Conversations with your GuDuu", language: language))
                            feature("slider.horizontal.3", AuthCopy.interface("Model selection for each task", language: language))
                            feature("laptopcomputer.and.iphone", AuthCopy.interface("One membership on iPhone, iPad and Mac", language: language))
                        }
                        VStack(alignment: .leading, spacing: 16) {
                            Text(AuthCopy.interface("Choose a membership plan", language: language))
                                .font(.system(size: 18, weight: .medium))
                            if wide {
                                HStack(spacing: 12) {
                                    ForEach(store.offers) { offer in planCard(offer) }
                                }
                            } else {
                                HStack(spacing: 4) {
                                    ForEach(store.offers) { offer in
                                        Button { selectedID = offer.id } label: {
                                            Text(offer.name).font(.system(size: 15, weight: .medium))
                                                .foregroundStyle(selected?.id == offer.id ? TerminalTheme.buttonInk : TerminalTheme.ink)
                                                .frame(maxWidth: .infinity).frame(minHeight: 44)
                                                .background(selected?.id == offer.id ? TerminalTheme.button : .clear,
                                                            in: RoundedRectangle(cornerRadius: 10))
                                        }.accessibilityAddTraits(selected?.id == offer.id ? .isSelected : [])
                                    }
                                }.padding(4).background(TerminalTheme.ink.opacity(0.04), in: RoundedRectangle(cornerRadius: 14))
                                if let selected { planCard(selected) }
                            }
                            if store.offers.isEmpty {
                                Text(AuthCopy.interface("Loading membership plans", language: language))
                                    .foregroundStyle(secondary).frame(maxWidth: .infinity, minHeight: 120)
                            }
                        }
                        Button { buyingTokens = true } label: {
                            HStack {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(AuthCopy.interface("Buy tokens", language: language)).font(.system(size: 14, weight: .medium))
                                    Text(AuthCopy.interface("Extra credits · No expiry", language: language)).font(.system(size: 12)).foregroundStyle(secondary)
                                }
                                Spacer()
                                Image(systemName: "chevron.right")
                            }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                        }.disabled(!store.topupsAvailable)
                            .fullScreenCover(isPresented: $buyingTokens) { AppleTopUpView(store: store, language: language) }
                        if !message.isEmpty {
                            Text(message).font(.system(size: 13)).foregroundStyle(secondary)
                                .accessibilityIdentifier("subscription.notice")
                        }
                        if !store.available || store.offers.isEmpty {
                            Button(AuthCopy.interface("AppleSubscriptions.Reload", language: language)) { Task { await store.load() } }
                                .buttonStyle(TerminalActionStyle()).disabled(store.busy)
                        }
                    }.padding(wide ? 32 : 24).frame(maxWidth: 960).frame(maxWidth: .infinity)
                }
                purchaseFooter(wide: wide)
            }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
        }.buttonStyle(TerminalControlStyle()).tint(TerminalTheme.accent)
            .modifier(AuthAppearance()).task { await store.load() }
            .onChange(of: scenePhase) { _, phase in
                if phase == .active { Task { await store.load(refreshProducts: false) } }
            }
            .onChange(of: store.syncedTransactionID) { _, value in
                if !value.isEmpty { dismiss() }
            }
    }

    private func planCard(_ offer: AppleSubscriptions.Offer) -> some View {
        let active = selected?.id == offer.id
        return Button { selectedID = offer.id } label: {
            VStack(alignment: .leading, spacing: 20) {
                HStack {
                    Text(offer.name).font(.system(size: 18, weight: .medium))
                    Spacer()
                    Image(systemName: active ? "checkmark.circle.fill" : "circle")
                        .foregroundStyle(active ? TerminalTheme.buttonInk : TerminalTheme.ink.opacity(0.18))
                        .font(.system(size: 20, weight: .regular))
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text(offer.credits.formatted()).font(.system(size: 28, weight: .medium)).monospacedDigit()
                    Text(store.testflightOnce ? AuthCopy.interface("plan credits", language: language) : AuthCopy.interface("credits · monthly allowance", language: language))
                        .font(.system(size: 12)).foregroundStyle(active ? TerminalTheme.buttonInk.opacity(0.65) : secondary)
                }
            }.padding(24).frame(maxWidth: .infinity, alignment: .leading)
                .foregroundStyle(active ? TerminalTheme.buttonInk : TerminalTheme.ink)
                .background(active ? TerminalTheme.button : TerminalTheme.panel,
                            in: RoundedRectangle(cornerRadius: 16))
                .overlay(RoundedRectangle(cornerRadius: 16)
                    .strokeBorder(active ? TerminalTheme.button : TerminalTheme.ink.opacity(0.08), lineWidth: 1))
                .contentShape(RoundedRectangle(cornerRadius: 16))
        }.accessibilityAddTraits(active ? .isSelected : [])
    }

    private func feature(_ icon: String, _ title: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon).font(.system(size: 16, weight: .regular))
                .foregroundStyle(TerminalTheme.accent).frame(width: 24)
            Text(title).font(.system(size: 14)).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func purchaseFooter(wide: Bool) -> some View {
        VStack(spacing: 12) {
            Divider()
            VStack(spacing: 12) {
                if store.sandbox {
                    Text(AuthCopy.interface("Sandbox · No real charge or production credits", language: language))
                        .font(.system(size: 12)).foregroundStyle(secondary)
                }
                Button {
                    if let selected { Task { await store.purchase(selected) } }
                } label: {
                    HStack(spacing: 12) {
                        if store.busy { TerminalLoading(color: TerminalTheme.buttonInk) }
                        Text(store.testflightOnce ? (store.testflightClaimed ? AuthCopy.interface("Plan purchased", language: language) : AuthCopy.format("Choose %@", language: language, selected?.name ?? "")) :
                            (currentSelection ? AuthCopy.interface("Current plan", language: language) : AuthCopy.format("Subscribe to %@", language: language, selected?.name ?? "GuDuu")))
                        Spacer()
                        if !store.testflightOnce, let selected { Text(AuthCopy.format("%@ / month", language: language, selected.product.displayPrice)).monospacedDigit() }
                        Image(systemName: "arrow.right")
                    }.frame(minHeight: 12).padding(.vertical, 8)
                }.buttonStyle(TerminalActionStyle(primary: true))
                    .disabled(store.busy || !store.available || selected == nil || currentSelection)
                HStack(spacing: 24) {
                    Button(AuthCopy.interface("Restore purchases", language: language)) { Task { await store.restore() } }
                        .disabled(store.busy || !store.available)
                    Link(AuthCopy.interface("Manage subscription", language: language), destination: URL(string: "https://apps.apple.com/account/subscriptions")!)
                }.font(.system(size: 12)).foregroundStyle(secondary).frame(minHeight: 28)
                if !store.testflightOnce {
                    Text(AuthCopy.interface("Renews monthly. Cancel in Apple subscription settings.", language: language))
                        .font(.system(size: 11)).foregroundStyle(secondary)
                }
            }.padding(.horizontal, wide ? 32 : 24).padding(.bottom, 16)
                .frame(maxWidth: 960).frame(maxWidth: .infinity)
        }.background(TerminalTheme.background)
    }
}

struct AppleTopUpView: View {
    let store: AppleSubscriptions
    let language: String
    @Environment(\.dismiss) private var dismiss
    @State private var selectedID = "co.guduu.mobile.credits.10000"
    private var selected: AppleSubscriptions.Offer? { store.topupOffers.first { $0.id == selectedID } ?? store.topupOffers.first }
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Button { dismiss() } label: { TerminalControlIcon(symbol: "chevron.left") }
                    .accessibilityLabel(AuthCopy.interface("inline.AppleSubscriptions.Back", language: language))
                Text(AuthCopy.interface("Buy tokens", language: language)).font(.system(size: 16, weight: .medium))
                Spacer()
                Text(AuthCopy.interface("One-time purchase", language: language)).font(.system(size: 12)).foregroundStyle(.secondary)
            }.padding(.horizontal, 16).padding(.vertical, 8)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    HStack(spacing: 16) {
                        GuDuuTerminalMark(ink: TerminalTheme.ink, accent: TerminalTheme.accent).frame(width: 44, height: 44)
                        VStack(alignment: .leading, spacing: 6) {
                            Text(AuthCopy.interface("More credits for GuDuu", language: language)).font(.system(size: 24, weight: .medium))
                            Text(AuthCopy.interface("Buy what you need. Credits do not expire.", language: language)).font(.system(size: 14)).foregroundStyle(.secondary)
                        }
                    }
                    VStack(alignment: .leading, spacing: 12) {
                        Label(AuthCopy.interface("Membership credits are used before purchased credits", language: language), systemImage: "checkmark")
                        Label(AuthCopy.interface("Bound to your GuDuu account across devices", language: language), systemImage: "laptopcomputer.and.iphone")
                        Label(AuthCopy.interface("One-time purchase. No automatic renewal.", language: language), systemImage: "creditcard")
                    }.font(.system(size: 14))
                    Text(AuthCopy.interface("Choose additional credits", language: language)).font(.system(size: 18, weight: .medium))
                    ForEach(store.topupOffers) { offer in
                        let active = selected?.id == offer.id
                        Button { selectedID = offer.id } label: {
                            HStack {
                                Text(offer.credits.formatted()).font(.system(size: 24, weight: .medium)).monospacedDigit()
                                Text(AuthCopy.interface("credits", language: language)).font(.system(size: 13)).foregroundStyle(active ? TerminalTheme.buttonInk.opacity(0.65) : TerminalTheme.ink.opacity(0.58))
                                Spacer()
                                Image(systemName: active ? "checkmark.circle.fill" : "circle").foregroundStyle(active ? TerminalTheme.buttonInk : TerminalTheme.accent)
                            }.padding(24).foregroundStyle(active ? TerminalTheme.buttonInk : TerminalTheme.ink)
                                .background(active ? TerminalTheme.button : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
                                .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(active ? TerminalTheme.button : TerminalTheme.ink.opacity(0.08), lineWidth: 1))
                        }.accessibilityAddTraits(selected?.id == offer.id ? .isSelected : [])
                    }
                    if store.topupOffers.isEmpty {
                        Text(store.sandbox && store.testflightOnce ? AuthCopy.interface("Credit packs are unavailable for this sandbox account", language: language) : AuthCopy.interface("No credit packs are currently available", language: language)).foregroundStyle(.secondary)
                        Button(AuthCopy.interface("inline.AppleSubscriptions.Reload", language: language)) { Task { await store.load() } }.buttonStyle(TerminalActionStyle())
                    }
                    Text(AuthCopy.interface("Credits are GuDuu billing units, not raw model token counts.", language: language)).font(.system(size: 12)).foregroundStyle(.secondary)
                    if !store.notice.isEmpty {
                        Text(store.notice == "synced" ? AuthCopy.interface("Purchase synced and balance updated", language: language) : store.notice == "pending" ? AuthCopy.interface("Waiting for Apple payment approval", language: language) : AuthCopy.interface("Purchase reconciliation is pending. Do not purchase again.", language: language))
                            .font(.system(size: 13)).foregroundStyle(.secondary)
                    }
                }.padding(24).frame(maxWidth: 800).frame(maxWidth: .infinity)
            }
            VStack(spacing: 12) {
                Divider()
                if store.sandbox { Text(AuthCopy.interface("Sandbox · No real charge or production credits", language: language)).font(.system(size: 12)).foregroundStyle(.secondary) }
                Button { if let selected { Task { await store.purchase(selected) } } } label: {
                    HStack {
                        if store.busy { TerminalLoading(color: TerminalTheme.buttonInk) }
                        Text(AuthCopy.interface("Buy ", language: language) + (selected?.name ?? AuthCopy.interface("credits", language: language)))
                        Spacer()
                        Text(selected?.product.displayPrice ?? "—")
                        Image(systemName: "arrow.right")
                    }.padding(.vertical, 8)
                }.buttonStyle(TerminalActionStyle(primary: true))
                    .disabled(store.busy || !store.topupsAvailable || selected == nil)
                Text(AuthCopy.interface("Credits sync to your GuDuu account after payment", language: language))
                    .font(.system(size: 11)).foregroundStyle(.secondary)
            }.padding(.horizontal, 24).padding(.bottom, 16).frame(maxWidth: 800).frame(maxWidth: .infinity)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .buttonStyle(TerminalControlStyle()).modifier(AuthAppearance()).task { await store.load() }
            .onChange(of: store.syncedTransactionID) { _, value in
                if !value.isEmpty { dismiss() }
            }
    }
}

/// Shared by iPhone, iPad and Mac. Sandbox balances never fill production buckets.
struct AccountBalancePresentation {
    let usage: NodeJSON
    let ai: NodeJSON
    var sandboxLedger: Bool { usage["environment"].text == "Sandbox" }
    private var production: NodeJSON { sandboxLedger ? usage["production"] : usage }
    private func bucket(_ key: String, fallback: NodeJSON) -> NodeJSON {
        let value = production[key]
        return value != .null || sandboxLedger ? value : fallback
    }
    var subscription: NodeJSON { bucket("subscription", fallback: ai["subscription"]) }
    var plan: NodeJSON { bucket("plan", fallback: ai["membership"]) }
    var purchased: NodeJSON { bucket("purchased", fallback: ai["membership"]["purchased"]) }
    var manualGift: NodeJSON { production["manual_gift"] }
    var membershipGift: NodeJSON { bucket("gift", fallback: ai["membership"]["gift"]) }
    var gifts: NodeJSON {
        let sources = [manualGift, membershipGift].filter { $0 != .null }
        guard !sources.isEmpty else { return .null }
        var totals: [String: NodeJSON] = [:]
        for key in ["limit", "used", "held", "available"] {
            var sum = 0.0
            for source in sources {
                let value = key == "limit" && source[key] == .null ? source["total"] : source[key]
                guard case .number(let n) = value, n.isFinite, n >= 0 else { return .null }
                sum += n
            }
            totals[key] = .number(sum)
        }
        return .object(totals)
    }
    var free: NodeJSON { usage["free"] != .null ? usage["free"] : ai["free_allowance"] }
    var daily: NodeJSON { usage["daily_claim"] != .null ? usage["daily_claim"] : ai["free_allowance"] }
    var canClaim: Bool {
        guard daily["claims_enabled"].flag, !daily["claimed_today"].flag,
              case .number(let amount) = daily["claimable"], amount.isFinite, amount > 0,
              case .number(let day) = daily["claim_day"], day.isFinite, day >= 0, day.rounded() == day,
              !ai["revision"].text.isEmpty else { return false }
        return true
    }
}
