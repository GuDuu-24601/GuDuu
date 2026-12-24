// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Offline visual study based on the owner's pale-green, fine-line reference.
struct SageLoginPreview: View {
    @State private var identifier = ""
    @State private var notice = false
    var isDark = false
    var isOcean = false
    private var paper: Color {
        isOcean ? Color(red: 0.004, green: 0.09, blue: 0.14)
            : isDark ? Color(red: 0.055, green: 0.12, blue: 0.095)
               : Color(red: 0.922, green: 0.941, blue: 0.894)
    }
    private var ink: Color {
        isOcean ? Color(red: 0.88, green: 0.92, blue: 0.96)
            : isDark ? Color(red: 0.86, green: 0.91, blue: 0.83)
               : Color(red: 0.15, green: 0.17, blue: 0.15)
    }
    private var secondary: Color {
        isOcean ? Color(red: 0.40, green: 0.56, blue: 0.68)
            : isDark ? Color(red: 0.57, green: 0.67, blue: 0.60)
               : Color(red: 0.43, green: 0.46, blue: 0.41)
    }

    private var accent: Color {
        isOcean ? Color(red: 0.25, green: 0.84, blue: 0.72)
            : (isDark ? Color(red: 0.65, green: 0.94, blue: 0.53) : ink)
    }

    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    HStack {
                        Text("GuDuu").font(.system(size: 38, weight: .regular, design: .monospaced)).tracking(-2)
                        Spacer()
                        Text("OS / 01").foregroundStyle(isOcean ? accent : ink).font(.system(size: 11, design: .monospaced))
                    }
                    .padding(.bottom, 24)
                    HStack(spacing: 12) {
                        Image(systemName: "terminal").font(.system(size: 20, weight: .light))
                        Text("IDENTITY").foregroundStyle(isOcean ? accent : ink).font(.system(size: 12, design: .monospaced))
                        Spacer()
                        Text("登錄 / 註冊").font(.system(size: 12))
                    }.padding(.horizontal, 18).frame(height: 52)
                        .overlay(Capsule().stroke((isOcean ? secondary : ink).opacity(0.65), lineWidth: 0.7))

                    Spacer(minLength: 38)
                    Text("HELLO, HUMAN.").font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(secondary).padding(.bottom, 12)
                    Text("歡迎回來。").font(.system(size: 34, weight: .regular)).tracking(-1)
                    Text("一個賬號，連接你的想法與協作。")
                        .font(.system(size: 13)).foregroundStyle(secondary).padding(.top, 12)

                    VStack(alignment: .leading, spacing: 18) {
                        HStack {
                            Text("01 / SIGN IN").font(.system(size: 11, design: .monospaced))
                            Spacer()
                            Image(systemName: "arrow.up.right").font(.system(size: 16, weight: .light))
                        }
                        Rectangle().fill(ink.opacity(0.35)).frame(height: 0.5)
                        Text("郵箱 / GuDuu 號").font(.system(size: 14))
                        HStack(spacing: 10) {
                            Text(">").foregroundStyle(isOcean ? accent : ink).font(.system(size: 19, design: .monospaced))
                            TextField("輸入郵箱或 12 位號碼", text: $identifier)
                                .font(.system(size: 14, design: .monospaced))
                                .keyboardType(.emailAddress).textInputAutocapitalization(.never)
                                .autocorrectionDisabled().submitLabel(.go)
                                .onSubmit { notice = true }
                        }.padding(.vertical, 10)
                        Rectangle().fill(ink.opacity(0.45)).frame(height: 0.5)
                        HStack(alignment: .top, spacing: 8) {
                            Image(systemName: "envelope").font(.system(size: 13, weight: .light))
                            Text("通過郵箱驗證碼繼續\n新郵箱驗證後自動註冊")
                                .font(.system(size: 12)).lineSpacing(5)
                        }.foregroundStyle(secondary)
                    }
                    .padding(22)
                    .overlay(RoundedRectangle(cornerRadius: 26).stroke((isOcean ? secondary : ink).opacity(0.65), lineWidth: 0.7))
                    .padding(.top, 28)

                    Button { notice = true } label: {
                        HStack {
                            Text("繼續").font(.system(size: 16, weight: .medium))
                            Spacer()
                            Text("ENTER").font(.system(size: 11, design: .monospaced))
                            Image(systemName: "arrow.right").font(.system(size: 18, weight: .light))
                        }.padding(.horizontal, 22).frame(height: 54)
                            .foregroundStyle(paper)
                            .background(accent, in: Capsule())
                    }.padding(.top, 14)

                    HStack {
                        Text("OTHER OPTIONS").font(.system(size: 10, design: .monospaced))
                        Spacer()
                        Text("其他登錄方式").font(.system(size: 10))
                    }.foregroundStyle(secondary).padding(.top, 28).padding(.bottom, 12)
                    HStack(spacing: 12) {
                        Button { notice = true } label: {
                            HStack(spacing: 10) {
                                Text("G").font(.system(size: 17, weight: .semibold))
                                Text("Google").font(.system(size: 14, design: .monospaced))
                            }.frame(maxWidth: .infinity).frame(height: 50)
                                .overlay(RoundedRectangle(cornerRadius: 18).stroke((isOcean ? secondary : ink).opacity(0.65), lineWidth: 0.7))
                        }
                        HStack(spacing: 8) {
                            Image(systemName: "apple.logo").font(.system(size: 18))
                            Text("稍後開放").font(.system(size: 12))
                        }.foregroundStyle(secondary).frame(maxWidth: .infinity).frame(height: 50)
                            .overlay(RoundedRectangle(cornerRadius: 18).stroke(ink.opacity(0.3), lineWidth: 0.7))
                    }
                    Spacer(minLength: 32)
                    Rectangle().fill(ink.opacity(0.4)).frame(height: 0.5).padding(.bottom, 14)
                    HStack {
                        Text("UI PREVIEW")
                        Spacer()
                        Text("© GUDUUOS INC.")
                    }.font(.system(size: 9, design: .monospaced)).foregroundStyle(secondary)
                }
                .frame(maxWidth: 440)
                .frame(minHeight: max(0, geometry.size.height - 44))
                .padding(.horizontal, 26).padding(.vertical, 22)
                .frame(maxWidth: .infinity)
            }.scrollDismissesKeyboard(.interactively)
        }
        .foregroundStyle(ink).tint(accent)
        .background {
            ZStack {
                paper
                if isOcean {
                    RadialGradient(colors: [accent.opacity(0.10), .clear], center: .topTrailing, startRadius: 0, endRadius: 370)
                    RadialGradient(colors: [Color(red: 0.25, green: 0.32, blue: 0.78).opacity(0.15), .clear], center: .bottomLeading, startRadius: 0, endRadius: 330)
                }
            }.ignoresSafeArea()
        }.preferredColorScheme(isDark || isOcean ? .dark : .light)
        .guduuDialog("淺色界面預覽", isPresented: $notice) {
            Button("知道了", role: .cancel) {}
        } message: { Text("此版本僅用於比較設計，不發送驗證碼或登錄請求。") }
    }
}

#Preview("淺色 · 細線鼠尾草綠") { SageLoginPreview() }

#Preview("深色 · 墨綠細線") { SageLoginPreview(isDark: true) }

#Preview("深海藍 · 青綠") { SageLoginPreview(isDark: true, isOcean: true) }
