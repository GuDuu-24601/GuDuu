// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

struct DawnHaze: View {
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        GeometryReader { g in
            let w = g.size.width, h = g.size.height
            let d = min(540, w * 0.91)
            ZStack {
                Circle().fill(Dawn.color(Dawn.mist).opacity(0.90)).frame(width: d).position(x: w * 0.12, y: h * 0.77)
                Circle().fill(Dawn.color(Dawn.mint).opacity(0.85)).frame(width: d).position(x: w * 0.91, y: h * 0.57)
                Circle().fill(Dawn.color(Dawn.peach).opacity(0.75)).frame(width: d).position(x: w * 0.21, y: h * 0.30)
            }.blur(radius: 70).opacity(scheme == .dark ? 0.6 : 1)
                .mask(LinearGradient(stops: [.init(color: .clear, location: 0), .init(color: .black, location: 0.18),
                    .init(color: .black, location: 0.72), .init(color: .clear, location: 1)], startPoint: .top, endPoint: .bottom))
        }.accessibilityHidden(true).allowsHitTesting(false)
    }
}

struct DawnCover: View {
    let width: CGFloat
    var title = "GuDuu"
    var body: some View {
        let edge = width * 0.04
        let shape = UnevenRoundedRectangle(topLeadingRadius: 2, bottomLeadingRadius: 2,
                                           bottomTrailingRadius: edge, topTrailingRadius: edge)
        ZStack {
            LinearGradient(colors: [Dawn.solid(0xF9DCCE), Dawn.solid(0xEFA67D), Dawn.solid(0xCADFEA)],
                           startPoint: .top, endPoint: .bottom)
            Canvas { ctx, size in
                let horizon = size.height * 0.46
                let sun = CGRect(x: width * 0.23, y: horizon - width * 0.27, width: width * 0.54, height: width * 0.54)
                var sky = ctx
                sky.clip(to: Path(CGRect(x: 0, y: 0, width: width, height: horizon)))
                sky.fill(Path(ellipseIn: sun), with: .linearGradient(
                    Gradient(colors: [Dawn.solid(0xF18E53), Dawn.solid(0xE57643)]),
                    startPoint: CGPoint(x: 0, y: sun.minY), endPoint: CGPoint(x: 0, y: horizon)))
                for i in 0..<13 {
                    let length = width * (0.91 - CGFloat(i % 4) * 0.075)
                    let rect = CGRect(x: (width - length) / 2, y: horizon + CGFloat(i) * width * 0.05,
                                      width: length, height: width * 0.005)
                    ctx.fill(Path(rect), with: .color(Dawn.solid(0xFFFDFA).opacity(i == 0 ? 0.8 : 0.34)))
                }
            }
            Text(verbatim: title).font(.system(size: width * 0.14, weight: .medium, design: .serif))
                .lineLimit(2).minimumScaleFactor(0.64).multilineTextAlignment(.center)
                .foregroundStyle(Dawn.solid(0x482F26)).padding(.horizontal, width * 0.08).offset(y: width * 0.14)
            LinearGradient(colors: [Dawn.solid(0x5A4632).opacity(0.22), .clear], startPoint: .leading, endPoint: .trailing)
                .frame(width: width * 0.05).frame(maxWidth: .infinity, alignment: .leading)
        }.frame(width: width, height: width * 1.4).clipShape(shape)
            .shadow(color: Dawn.solid(0x5A4632).opacity(0.18), radius: 6, y: 3)
            .shadow(color: Dawn.solid(0xEFA67D).opacity(0.55), radius: width * 0.22, y: 10)
            .accessibilityHidden(true)
    }
}

struct DawnRuler: View {
    let fraction: Double
    var body: some View {
        Canvas { ctx, size in
            let count = max(1, Int(size.width / 3.6))
            let marker = max(0, min(1, fraction)) * size.width
            for i in 0...count {
                let x = CGFloat(i) * (size.width - 1) / CGFloat(count)
                let major = i.isMultiple(of: 8)
                let height: CGFloat = major ? 20 : 13
                let color = Dawn.color(x <= marker ? Dawn.read : Dawn.tick)
                ctx.fill(Path(CGRect(x: x, y: size.height - height, width: 1, height: height)),
                         with: .color(color.opacity(major ? 1 : x <= marker ? 0.75 : 0.7)))
            }
            ctx.fill(Path(CGRect(x: marker - 0.75, y: 8, width: 1.5, height: 24)), with: .color(Dawn.ember))
            var caret = Path()
            caret.addLines([CGPoint(x: marker - 7, y: 0), CGPoint(x: marker + 7, y: 0), CGPoint(x: marker, y: 9)])
            caret.closeSubpath()
            ctx.fill(caret, with: .color(Dawn.ember))
        }.frame(height: Dawn.ruler)
    }
}

extension View {
    @ViewBuilder func dawnCard(legacyRadius: CGFloat = 12, legacyOpacity: Double = 1) -> some View {
        if Duet.active {
            background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: Duet.radius))
                .overlay(RoundedRectangle(cornerRadius: Duet.radius).strokeBorder(TerminalTheme.border, lineWidth: 0.6))
        } else if Dawn.active {
            background(Dawn.color(Dawn.cream), in: RoundedRectangle(cornerRadius: Dawn.radius, style: .continuous))
                .shadow(color: Dawn.color(Dawn.shade).opacity(0.06), radius: 18, y: 6)
        } else {
            background(TerminalTheme.panel.opacity(legacyOpacity), in: RoundedRectangle(cornerRadius: legacyRadius))
        }
    }

    @ViewBuilder func dawnCircle() -> some View {
        if Duet.active {
            frame(width: 46, height: 46).background(TerminalTheme.background, in: Circle())
                .overlay(Circle().strokeBorder(TerminalTheme.border, lineWidth: 0.8))
                .shadow(color: Color.black.opacity(0.055), radius: 5, y: 3)
        } else if Dawn.active {
            frame(width: Dawn.control, height: Dawn.control)
                .background(Dawn.color(Dawn.cream), in: Circle())
                .shadow(color: Dawn.color(Dawn.shade).opacity(0.08), radius: 12, y: 4)
        } else { self }
    }
}

struct DawnPearl: View {
    var body: some View {
        Circle().fill(RadialGradient(colors: [Dawn.color(Dawn.cream), Dawn.color(Dawn.peach),
            Dawn.color(Dawn.mist), Dawn.color(Dawn.mint)], center: UnitPoint(x: 0.28, y: 0.27),
            startRadius: 1, endRadius: 42))
            .overlay(Circle().strokeBorder(Dawn.color(Dawn.cream), lineWidth: 1))
            .shadow(color: Dawn.color(Dawn.peach).opacity(0.55), radius: 12, y: 4)
            .accessibilityHidden(true)
    }
}

/// A small sunrise and a ruled horizon, used for chapter headings only.
struct DawnHorizon: View {
    var body: some View {
        HStack(alignment: .bottom, spacing: 5) {
            Circle().fill(Dawn.ember).frame(width: 24, height: 24)
                .frame(height: 12, alignment: .top).clipped()
            Rectangle().fill(Dawn.color(Dawn.tick)).frame(height: 1)
        }.accessibilityHidden(true)
    }
}

struct DawnChapterHeading: View {
    let subtitle: String
    let title: String
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(subtitle).font(Dawn.label).foregroundStyle(TerminalTheme.secondary).lineLimit(1)
            Text(title).font(Dawn.date).tracking(-0.4).lineLimit(1).truncationMode(.tail)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

extension View {
    @ViewBuilder func dawnTile(selected: Bool = false) -> some View {
        if Duet.active {
            self.background(selected ? TerminalTheme.selection : TerminalTheme.panel,
                            in: RoundedRectangle(cornerRadius: Duet.radius))
        } else if Dawn.active {
            self.background(selected ? Dawn.color(Dawn.tint) : Dawn.color(Dawn.cream),
                            in: RoundedRectangle(cornerRadius: Dawn.tileRadius))
                .shadow(color: Dawn.color(Dawn.shade).opacity(0.06), radius: 12, y: 4)
        } else { self }
    }
}
