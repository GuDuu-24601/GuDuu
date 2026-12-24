// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

// GuDuu logo (owner approved 2026-12-24): the closed eyes of a sleeping face are the last two
// letters of the name. One geometry for the vector files, the App icon and the in-app coin;
// GuDuuMark in GuDuu/DesignSystem/GuDuuFace.swift draws the same numbers.
// Usage: swift scripts/export_brand.swift <repository root>
let root = URL(fileURLWithPath: CommandLine.arguments[1])
let assets = root.appendingPathComponent("GuDuu/Resources/Assets.xcassets")
let vectors = root.appendingPathComponent("docs/brand")
try FileManager.default.createDirectory(at: vectors, withIntermediateDirectories: true)

let blue = "#005EC8", orange = "#FF8A1F", night = "#10151F"
let eyes = "M-44 -9V4a17 17 0 0 0 34 0V-9M10 -9V4a17 17 0 0 0 34 0V-9"
let leftBrow = "M-36 -32h18", rightBrow = "M15 -33Q28 -26 40 -35"

func mark(_ body: String, brow: String, transform: String, width: Int = 13) -> String {
    """
    <g transform="\(transform)" fill="none" stroke-width="\(width)" stroke-linecap="round" stroke-linejoin="round">\
    <path stroke="\(body)" d="\(eyes)\(leftBrow)"/><path stroke="\(brow)" d="\(rightBrow)"/></g>
    """
}
func save(_ svg: String, _ name: String) throws {
    try (svg + "\n").write(to: vectors.appendingPathComponent(name), atomically: true, encoding: .utf8)
}
let ns = "xmlns=\"http://www.w3.org/2000/svg\""
try save("<svg \(ns) viewBox=\"0 0 104 72\">\(mark(blue, brow: orange, transform: "translate(52 43)"))</svg>", "guduu-mark.svg")
try save("<svg \(ns) viewBox=\"0 0 142 142\"><rect width=\"142\" height=\"142\" rx=\"32\" fill=\"\(blue)\"/>\(mark("#fff", brow: orange, transform: "translate(71 78)"))</svg>", "guduu-icon.svg")
let letters = "M43 -23.5A25.5 25.5 0 1 0 50.5 -5.5H31M70.5 -9V3a17 17 0 0 0 34 0V-9M124.5 -31V20H134.5A25.5 25.5 0 0 0 134.5 -31ZM180 -9V3a17 17 0 0 0 34 0V-9M234 -9V3a17 17 0 0 0 34 0V-9M188 -31h18"
for (name, ink) in [("guduu-wordmark.svg", blue), ("guduu-wordmark-dark.svg", "#fff")] {
    try save("<svg \(ns) viewBox=\"0 0 284 76\"><g transform=\"translate(8 44)\" fill=\"none\" stroke-width=\"12\" stroke-linecap=\"round\" stroke-linejoin=\"round\"><path stroke=\"\(ink)\" d=\"\(letters)\"/><path stroke=\"\(orange)\" d=\"M239 -32Q252 -25 264 -34\"/></g></svg>", name)
}

func color(_ hex: String) -> CGColor {
    let digits = hex.count == 4 ? hex.dropFirst().map { "\($0)\($0)" }.joined() : String(hex.dropFirst())
    let value = Int(digits, radix: 16)!
    return CGColor(srgbRed: CGFloat(value >> 16) / 255, green: CGFloat(value >> 8 & 255) / 255, blue: CGFloat(value & 255) / 255, alpha: 1)
}
/// An opaque square: the system rounds the App icon's corners itself.
func icon(_ size: Int, background: String, body: String, brow: String, to path: String) {
    let ctx = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8, bytesPerRow: size * 4,
                        space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
    let unit = CGFloat(size) / 142
    ctx.setFillColor(color(background)); ctx.fill(CGRect(x: 0, y: 0, width: size, height: size))
    ctx.translateBy(x: 0, y: CGFloat(size)); ctx.scaleBy(x: unit, y: -unit); ctx.translateBy(x: 71, y: 78)
    ctx.setLineWidth(13); ctx.setLineCap(.round); ctx.setLineJoin(.round)
    for x: CGFloat in [-27, 27] {
        ctx.move(to: CGPoint(x: x - 17, y: -9)); ctx.addLine(to: CGPoint(x: x - 17, y: 4))
        ctx.addArc(center: CGPoint(x: x, y: 4), radius: 17, startAngle: .pi, endAngle: 0, clockwise: true)
        ctx.addLine(to: CGPoint(x: x + 17, y: -9))
    }
    ctx.move(to: CGPoint(x: -36, y: -32)); ctx.addLine(to: CGPoint(x: -18, y: -32))
    ctx.setStrokeColor(color(body)); ctx.strokePath()
    ctx.move(to: CGPoint(x: 15, y: -33)); ctx.addQuadCurve(to: CGPoint(x: 40, y: -35), control: CGPoint(x: 28, y: -26))
    ctx.setStrokeColor(color(brow)); ctx.strokePath()
    let url = assets.appendingPathComponent(path)
    let destination = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)!
    CGImageDestinationAddImage(destination, ctx.makeImage()!, nil)
    precondition(CGImageDestinationFinalize(destination))
}
icon(1024, background: blue, body: "#fff", brow: orange, to: "AppIcon.appiconset/app-icon.png")
icon(1024, background: night, body: "#fff", brow: orange, to: "AppIcon.appiconset/app-icon-dark.png")
icon(1024, background: "#000", body: "#fff", brow: "#B8B8B8", to: "AppIcon.appiconset/app-icon-tinted.png")
icon(512, background: blue, body: "#fff", brow: orange, to: "AppCoin.imageset/app-coin.png")
