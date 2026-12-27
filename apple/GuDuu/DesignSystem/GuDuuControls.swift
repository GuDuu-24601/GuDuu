// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

// GuDuu's own small controls in place of the system switch, segmented picker, stepper,
// slider and progress indicators, drawn to the owner-approved design (2026-12-15):
// - switch: 34×20 flat track, 16 pt white knob; on = accent, off = light gray;
// - segmented: light gray groove, white sliding segment, selected label in accent;
// - stepper: number in the middle, thin-ruled − and + on each side;
// - slider: thin track filled with accent on the left, white knob with an accent ring;
// - progress: accent spinner arc on a gray ring, and a thin accent bar.

extension View {
    /// Draws every `Toggle` and `ProgressView` below this view in the GuDuu style.
    func guduuControlStyles() -> some View {
        toggleStyle(GuDuuToggleStyle()).progressViewStyle(GuDuuProgressStyle())
    }
}

enum GuDuuControlMetrics {
    static let switchSize = CGSize(width: 34, height: 20)
    static let knob: CGFloat = 16
    static let track: CGFloat = 4
    static let sliderKnob: CGFloat = 16
    static let spinner: CGFloat = 16
    static let stepperButton: CGFloat = 26
    static let stepperValue: CGFloat = 30

    /// The slider value for a horizontal position `x` across a track of `width`.
    static func sliderValue(x: CGFloat, width: CGFloat, range: ClosedRange<Double>) -> Double {
        guard width > 0, range.upperBound > range.lowerBound else { return range.lowerBound }
        let fraction = min(max(Double(x / width), 0), 1)
        return range.lowerBound + fraction * (range.upperBound - range.lowerBound)
    }

    /// How far along `range` a value is, from 0 to 1.
    static func fraction(_ value: Double, in range: ClosedRange<Double>) -> Double {
        guard range.upperBound > range.lowerBound else { return 0 }
        return min(max((value - range.lowerBound) / (range.upperBound - range.lowerBound), 0), 1)
    }
}

// MARK: - Switch

struct GuDuuToggleStyle: ToggleStyle {
    var showsLabel = true
    func makeBody(configuration: Configuration) -> some View {
        GuDuuSwitchRow(configuration: configuration, showsLabel: showsLabel)
    }
}

private struct GuDuuSwitchRow: View {
    let configuration: ToggleStyleConfiguration
    @Environment(\.isEnabled) private var enabled
    var showsLabel = true

    // A Button, so a click, a tap and an assistive press all flip the switch.
    // With `switchOnly()` only the switch shows; the label still names it for assistive tech.
    var body: some View {
        Button(action: flip) {
            if !showsLabel {
                GuDuuSwitch(isOn: configuration.isOn)
                    .background(configuration.label.frame(width: 0, height: 0).clipped().allowsHitTesting(false))
            } else {
                HStack(spacing: 10) {
                    configuration.label
                    Spacer(minLength: 8)
                    GuDuuSwitch(isOn: configuration.isOn)
                }
                .contentShape(Rectangle())
            }
        }
        .buttonStyle(.plain)
        .opacity(enabled ? 1 : 0.4)
        .accessibilityAddTraits(.isToggle)
        .accessibilityValue(configuration.isOn ? Text("1") : Text("0"))
    }

    private func flip() {
        withAnimation(.easeOut(duration: 0.15)) { configuration.isOn.toggle() }
    }
}

struct GuDuuSwitch: View {
    let isOn: Bool
    var body: some View {
        let size = GuDuuControlMetrics.switchSize, knob = GuDuuControlMetrics.knob
        ZStack(alignment: isOn ? .trailing : .leading) {
            Capsule().fill(isOn ? TerminalTheme.accent : TerminalTheme.border)
            Circle().fill(Dawn.active ? TerminalTheme.buttonInk : Color.white)
                .overlay(Circle().stroke(isOn ? Color.clear : TerminalTheme.secondary.opacity(0.28), lineWidth: 1))
                .frame(width: knob, height: knob)
                .padding(2)
        }
        .frame(width: size.width, height: size.height)
        .accessibilityHidden(true)
    }
}

// MARK: - Segmented picker

/// GuDuu segmented choice in place of `Picker` with `.segmented` style.
struct GuDuuSegmented<Value: Hashable>: View {
    let title: String
    @Binding var selection: Value
    let options: [(value: Value, label: String)]
    @Environment(\.isEnabled) private var enabled
    @Namespace private var slider

    init(_ title: String, selection: Binding<Value>, options: [(value: Value, label: String)]) {
        self.title = title
        _selection = selection
        self.options = options
    }

    var body: some View {
        HStack(spacing: 2) {
            ForEach(options.indices, id: \.self) { index in
                let option = options[index]
                let selected = option.value == selection
                Button {
                    withAnimation(Dawn.active ? Dawn.swap : .easeOut(duration: 0.16)) { selection = option.value }
                } label: {
                    Text(option.label)
                        .font(.system(size: Duet.desk ? 16 : 12, weight: selected ? .medium : .regular))
                        .foregroundStyle(selected ? (Dawn.active ? TerminalTheme.buttonInk : TerminalTheme.accent) : TerminalTheme.secondary)
                        .lineLimit(1).minimumScaleFactor(0.8)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 5)
                        .background {
                            if selected {
                                RoundedRectangle(cornerRadius: Dawn.active ? 30 : 6).fill(Dawn.active ? TerminalTheme.button : TerminalTheme.background)
                                    .overlay(RoundedRectangle(cornerRadius: 6).stroke(TerminalTheme.border, lineWidth: Dawn.active ? 0 : 1))
                                    .matchedGeometryEffect(id: "segment", in: slider)
                            }
                        }
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(2)
        .background(Dawn.active ? Dawn.color(Dawn.chip) : TerminalTheme.sidebar, in: RoundedRectangle(cornerRadius: Dawn.active ? 30 : 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(TerminalTheme.border, lineWidth: Dawn.active ? 0 : 1))
        .opacity(enabled ? 1 : 0.4)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(title)
    }
}

// MARK: - Stepper

/// GuDuu number stepper in place of `Stepper`: the title on the left, then − value +.
struct GuDuuStepper: View {
    let title: String
    @Binding var value: Int
    let range: ClosedRange<Int>
    var step = 1
    @Environment(\.isEnabled) private var enabled

    init(_ title: String, value: Binding<Int>, in range: ClosedRange<Int>, step: Int = 1) {
        self.title = title
        _value = value
        self.range = range
        self.step = step
    }

    var body: some View {
        HStack(spacing: 10) {
            Text(title).foregroundStyle(TerminalTheme.ink)
            Spacer(minLength: 8)
            HStack(spacing: 0) {
                button("minus", enabled: value > range.lowerBound) { value = max(range.lowerBound, value - step) }
                Rectangle().fill(TerminalTheme.border).frame(width: 1)
                Text("\(value)")
                    .font(.system(size: 13)).monospacedDigit()
                    .foregroundStyle(TerminalTheme.ink)
                    .frame(width: GuDuuControlMetrics.stepperValue)
                Rectangle().fill(TerminalTheme.border).frame(width: 1)
                button("plus", enabled: value < range.upperBound) { value = min(range.upperBound, value + step) }
            }
            .frame(height: 26)
            .overlay(RoundedRectangle(cornerRadius: 7).stroke(TerminalTheme.border, lineWidth: 1))
            .clipShape(RoundedRectangle(cornerRadius: 7))
            .accessibilityHidden(true)
        }
        .opacity(enabled ? 1 : 0.4)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(title)
        .accessibilityValue("\(value)")
        .accessibilityAdjustableAction { direction in
            switch direction {
            case .increment: value = min(range.upperBound, value + step)
            case .decrement: value = max(range.lowerBound, value - step)
            @unknown default: break
            }
        }
    }

    private func button(_ symbol: String, enabled: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 11, weight: .medium))
                .foregroundStyle(TerminalTheme.secondary)
                .frame(width: GuDuuControlMetrics.stepperButton).frame(maxHeight: .infinity)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .opacity(enabled ? 1 : 0.35)
    }
}

// MARK: - Slider

/// GuDuu slider in place of `Slider`.
struct GuDuuSlider: View {
    @Binding var value: Double
    let range: ClosedRange<Double>
    var label: String = ""
    @Environment(\.isEnabled) private var enabled

    init(value: Binding<Double>, in range: ClosedRange<Double>, label: String = "") {
        _value = value
        self.range = range
        self.label = label
    }

    var body: some View {
        let knob = GuDuuControlMetrics.sliderKnob, track = GuDuuControlMetrics.track
        GeometryReader { geometry in
            let width = max(0, geometry.size.width - knob)
            let x = CGFloat(GuDuuControlMetrics.fraction(value, in: range)) * width
            ZStack(alignment: .leading) {
                Capsule().fill(TerminalTheme.border).frame(height: track).padding(.horizontal, knob / 2)
                Capsule().fill(TerminalTheme.accent).frame(width: x + knob / 2, height: track).padding(.leading, knob / 2)
                Circle().fill(Dawn.active ? TerminalTheme.buttonInk : Color.white)
                    .overlay(Circle().stroke(TerminalTheme.accent, lineWidth: 1.5))
                    .frame(width: knob, height: knob)
                    .offset(x: x)
            }
            .frame(height: geometry.size.height)
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 0).onChanged { drag in
                guard enabled else { return }
                value = GuDuuControlMetrics.sliderValue(x: drag.location.x - knob / 2, width: width, range: range)
            })
        }
        .frame(height: 20)
        .opacity(enabled ? 1 : 0.4)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(label)
        .accessibilityValue("\(Int((GuDuuControlMetrics.fraction(value, in: range) * 100).rounded()))%")
        .accessibilityAdjustableAction { direction in
            let stepSize = (range.upperBound - range.lowerBound) / 20
            switch direction {
            case .increment: value = min(range.upperBound, value + stepSize)
            case .decrement: value = max(range.lowerBound, value - stepSize)
            @unknown default: break
            }
        }
    }
}

// MARK: - Progress

/// GuDuu spinner (no value) and thin bar (with a value) in place of the system progress views.
struct GuDuuProgressStyle: ProgressViewStyle {
    func makeBody(configuration: Configuration) -> some View {
        if let fraction = configuration.fractionCompleted {
            GuDuuProgressBar(fraction: fraction)
        } else {
            HStack(spacing: 8) {
                GuDuuSpinner()
                configuration.label?.font(.system(size: 12)).foregroundStyle(TerminalTheme.secondary)
            }
        }
    }
}

struct GuDuuProgressBar: View {
    let fraction: Double
    var body: some View {
        GeometryReader { geometry in
            ZStack(alignment: .leading) {
                Capsule().fill(TerminalTheme.border)
                Capsule().fill(TerminalTheme.accent)
                    .frame(width: geometry.size.width * CGFloat(min(max(fraction, 0), 1)))
            }
        }
        .frame(height: GuDuuControlMetrics.track)
        .accessibilityElement()
        .accessibilityValue("\(Int((min(max(fraction, 0), 1) * 100).rounded()))%")
    }
}

struct GuDuuSpinner: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var turning = false
    var body: some View {
        let size = GuDuuControlMetrics.spinner
        ZStack {
            Circle().stroke(TerminalTheme.border, lineWidth: 2)
            Circle().trim(from: 0, to: 0.25)
                .stroke(TerminalTheme.accent, style: StrokeStyle(lineWidth: 2, lineCap: .round))
                .rotationEffect(.degrees(turning ? 360 : 0))
        }
        .frame(width: size, height: size)
        .onAppear {
            guard !reduceMotion else { return }
            withAnimation(.linear(duration: 0.8).repeatForever(autoreverses: false)) { turning = true }
        }
        .accessibilityElement()
        .accessibilityAddTraits(.updatesFrequently)
    }
}

// MARK: - Call-site wrappers

/// A `Toggle` that always uses the GuDuu switch, including inside sheets, which on
/// Mac Catalyst do not inherit the app-wide toggle style.
struct GuDuuToggle<Label: View>: View {
    @Binding var isOn: Bool
    let label: Label
    private var showsLabel = true

    init(isOn: Binding<Bool>, @ViewBuilder label: () -> Label) {
        _isOn = isOn
        self.label = label()
    }

    var body: some View {
        Toggle(isOn: $isOn) { label }.toggleStyle(GuDuuToggleStyle(showsLabel: showsLabel))
    }

    /// Shows only the switch, for rows that already show the title beside it.
    func switchOnly() -> Self {
        var copy = self
        copy.showsLabel = false
        return copy
    }
}

extension GuDuuToggle where Label == Text {
    init(_ key: LocalizedStringKey, isOn: Binding<Bool>) {
        self.init(isOn: isOn) { Text(key) }
    }

    init<S: StringProtocol>(_ title: S, isOn: Binding<Bool>) {
        self.init(isOn: isOn) { Text(title) }
    }
}
