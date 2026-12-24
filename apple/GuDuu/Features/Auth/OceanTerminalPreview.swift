// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Offline composition study following the owner's terminal website reference.
struct OceanTerminalPreview: View {
    @State private var identifier = ""
    @State private var notice = false
    private let background = Color(red: 0.004, green: 0.085, blue: 0.135)
    private let border = Color(red: 0.12, green: 0.22, blue: 0.28)
    private let text = Color(red: 0.88, green: 0.92, blue: 0.96)
    private let muted = Color(red: 0.40, green: 0.57, blue: 0.70)
    private let teal = Color(red: 0.25, green: 0.86, blue: 0.73)
    private let blue = Color(red: 0.35, green: 0.40, blue: 1)
    private let orange = Color(red: 1, green: 0.64, blue: 0.36)

    var body: some View {
        GeometryReader { geometry in
            VStack(spacing: 0) {
                HStack(spacing: 0) {
                    Text("{GuDuu}").foregroundStyle(teal)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 16)
                    Text("_hello").foregroundStyle(text)
                        .frame(width: 76, height: 45)
                        .overlay(alignment: .bottom) { orange.frame(height: 2) }
                        .overlay(alignment: .leading) { border.frame(width: 0.5) }
                    Button { notice = true } label: {
                        Text("_about").foregroundStyle(muted).frame(width: 72, height: 45)
                    }.overlay(alignment: .leading) { border.frame(width: 0.5) }
                }
                .font(.system(size: 12, design: .monospaced))
                .overlay(alignment: .bottom) { border.frame(height: 0.5) }

                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        Text("Hi all, I am").font(.system(size: 16, design: .monospaced))
                        Text("GuDuu").font(.system(size: 51, weight: .regular, design: .monospaced))
                            .tracking(-2).padding(.top, 12)
                        Text("> your AI companion_")
                            .font(.system(size: 18, design: .monospaced))
                            .foregroundStyle(blue).padding(.top, 8)
                            .minimumScaleFactor(0.75).lineLimit(1)
                        VStack(alignment: .leading, spacing: 7) {
                            Text("// 連接你的想法、夥伴與 AI")
                            Text("// 輸入郵箱或 GuDuu 號以繼續")
                        }.font(.system(size: 12, design: .monospaced))
                            .foregroundStyle(muted).padding(.top, 28)

                        VStack(alignment: .leading, spacing: 20) {
                            HStack {
                                Text("// sign in").font(.system(size: 13, weight: .semibold, design: .monospaced))
                                Spacer()
                                Image(systemName: "terminal").foregroundStyle(teal)
                            }
                            VStack(alignment: .leading, spacing: 11) {
                                Text("email_or_guduu_id")
                                    .font(.system(size: 11, design: .monospaced)).foregroundStyle(teal)
                                HStack(spacing: 9) {
                                    Text(">").foregroundStyle(teal)
                                    TextField("郵箱 / 12 位 GuDuu 號", text: $identifier)
                                        .font(.system(size: 13, design: .monospaced))
                                        .keyboardType(.emailAddress).textInputAutocapitalization(.never)
                                        .autocorrectionDisabled().submitLabel(.go)
                                        .onSubmit { notice = true }
                                }
                                .padding(14).frame(minHeight: 52)
                                .background(background.opacity(0.85), in: RoundedRectangle(cornerRadius: 6))
                                .overlay(RoundedRectangle(cornerRadius: 6).stroke(teal.opacity(0.25), lineWidth: 0.5))
                            }
                            Button { notice = true } label: {
                                HStack {
                                    Text("繼續登錄").font(.system(size: 14, weight: .medium))
                                    Spacer()
                                    Text("enter ↵").font(.system(size: 12, design: .monospaced))
                                }.foregroundStyle(background).padding(.horizontal, 15).frame(height: 46)
                                    .background(orange, in: RoundedRectangle(cornerRadius: 5))
                            }
                            Text("// 無需密碼\n// 新郵箱驗證後自動註冊")
                                .font(.system(size: 11, design: .monospaced)).lineSpacing(5)
                                .foregroundStyle(muted)
                        }
                        .padding(20)
                        .background {
                            LinearGradient(colors: [Color(red: 0.07, green: 0.29, blue: 0.29), Color(red: 0.07, green: 0.18, blue: 0.29)], startPoint: .topLeading, endPoint: .bottomTrailing)
                        }
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                        .overlay(RoundedRectangle(cornerRadius: 10).stroke(teal.opacity(0.30), lineWidth: 0.6))
                        .padding(.top, 28)

                        HStack(spacing: 8) {
                            Text("continue_with").foregroundStyle(blue)
                            Text("=").foregroundStyle(text)
                        }.font(.system(size: 12, design: .monospaced)).padding(.top, 26)
                        HStack(spacing: 14) {
                            Button { notice = true } label: {
                                Text("Google ↗").foregroundStyle(teal).underline()
                                    .frame(minHeight: 44)
                            }
                            Text("/").foregroundStyle(muted)
                            Text("Apple · 稍後開放").foregroundStyle(muted)
                        }.font(.system(size: 12, design: .monospaced))
                    }
                    .frame(maxWidth: 440, alignment: .leading)
                    .padding(.horizontal, 24).padding(.top, 42).padding(.bottom, 24)
                    .frame(maxWidth: .infinity)
                }.scrollDismissesKeyboard(.interactively)

                HStack {
                    Text("_identity")
                    Spacer()
                    Text("UI PREVIEW").font(.system(size: 9, design: .monospaced))
                    Circle().fill(teal).frame(width: 5, height: 5)
                }
                .font(.system(size: 11, design: .monospaced)).foregroundStyle(muted)
                .padding(.horizontal, 14).frame(height: 36)
                .overlay(alignment: .top) { border.frame(height: 0.5) }
            }
            .background {
                ZStack {
                    background
                    RadialGradient(colors: [teal.opacity(0.12), .clear], center: .center, startRadius: 0, endRadius: 320)
                    RadialGradient(colors: [blue.opacity(0.13), .clear], center: .bottomTrailing, startRadius: 0, endRadius: 260)
                }
            }
            .overlay(RoundedRectangle(cornerRadius: 7).stroke(border, lineWidth: 0.7))
            .clipShape(RoundedRectangle(cornerRadius: 7))
            .padding(.horizontal, 14).padding(.vertical, 8)
        }
        .foregroundStyle(text).tint(teal)
        .background(Color(red: 0.005, green: 0.05, blue: 0.075).ignoresSafeArea())
        .preferredColorScheme(.dark)
        .guduuDialog("登錄界面預覽", isPresented: $notice) {
            Button("知道了", role: .cancel) {}
        } message: { Text("當前僅預覽設計，不發起登錄或驗證碼請求。") }
    }
}

#Preview("參考終端網頁 · 登錄") { OceanTerminalPreview() }
