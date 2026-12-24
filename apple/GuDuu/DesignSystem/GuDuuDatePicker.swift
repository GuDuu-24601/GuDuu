// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// GuDuu date and time picker in place of the system `DatePicker`: a row with a date chip and a
/// time chip. The date chip opens a GuDuu month calendar, the time chip an hour and minute list.
/// Every change is clamped to `range`, and dates are read in `timeZone`.
struct GuDuuDatePicker: View {
    enum Parts { case dateAndTime, time }

    let title: String
    @Binding var selection: Date
    var range: ClosedRange<Date>?
    var parts: Parts
    var timeZone: TimeZone
    @State private var editingDate = false
    @State private var editingTime = false

    init(_ title: String, selection: Binding<Date>, in range: ClosedRange<Date>? = nil,
         parts: Parts = .dateAndTime, timeZone: TimeZone = .current) {
        self.title = title
        _selection = selection
        self.range = range
        self.parts = parts
        self.timeZone = timeZone
    }

    init(_ title: String, selection: Binding<Date>, in range: PartialRangeFrom<Date>,
         parts: Parts = .dateAndTime, timeZone: TimeZone = .current) {
        self.init(title, selection: selection, in: range.lowerBound...Date.distantFuture, parts: parts, timeZone: timeZone)
    }

    private var calendar: Calendar { GuDuuDateMath.calendar(timeZone) }

    var body: some View {
        HStack(spacing: 8) {
            Text(title).foregroundStyle(TerminalTheme.ink)
            Spacer(minLength: 8)
            if parts == .dateAndTime {
                chip(selection.formatted(GuDuuDateMath.style(calendar, date: .abbreviated, time: .omitted))) { editingDate = true }
                    .guduuPopover(isPresented: $editingDate) {
                        GuDuuCalendarCard(selection: $selection, range: range, calendar: calendar)
                    }
                    .accessibilityLabel(title)
            }
            chip(selection.formatted(GuDuuDateMath.style(calendar, date: .omitted, time: .shortened))) { editingTime = true }
                .guduuPopover(isPresented: $editingTime) {
                    GuDuuTimeCard(selection: $selection, range: range, calendar: calendar)
                }
                .accessibilityLabel(parts == .time ? title : title + " · " + AuthCopy.interface("Time", language: AuthCopy.language))
        }
        .onAppear { selection = GuDuuDateMath.clamp(selection, to: range) }
    }

    private func chip(_ text: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(text).font(.system(size: 13).monospacedDigit()).foregroundStyle(TerminalTheme.ink)
                .padding(.horizontal, 10).padding(.vertical, 5)
                .background(TerminalTheme.selection, in: RoundedRectangle(cornerRadius: 7))
        }
        .buttonStyle(.plain)
    }
}

enum GuDuuDateMath {
    static func calendar(_ timeZone: TimeZone) -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        calendar.locale = Locale(identifier: AuthCopy.language)
        return calendar
    }

    static func style(_ calendar: Calendar, date: Date.FormatStyle.DateStyle, time: Date.FormatStyle.TimeStyle) -> Date.FormatStyle {
        Date.FormatStyle(date: date, time: time, locale: calendar.locale ?? .current, calendar: calendar, timeZone: calendar.timeZone)
    }

    static func clamp(_ date: Date, to range: ClosedRange<Date>?) -> Date {
        guard let range else { return date }
        return min(max(date, range.lowerBound), range.upperBound)
    }

    /// `day`'s calendar date with `time`'s hour and minute, clamped to `range`.
    static func combine(day: Date, time: Date, calendar: Calendar, range: ClosedRange<Date>?) -> Date {
        var parts = calendar.dateComponents([.year, .month, .day], from: day)
        let clock = calendar.dateComponents([.hour, .minute], from: time)
        parts.hour = clock.hour
        parts.minute = clock.minute
        return clamp(calendar.date(from: parts) ?? day, to: range)
    }

    /// `date` with only the hour and/or minute replaced, clamped to `range`.
    static func setting(hour: Int? = nil, minute: Int? = nil, of date: Date, calendar: Calendar, range: ClosedRange<Date>?) -> Date {
        var parts = calendar.dateComponents([.year, .month, .day, .hour, .minute], from: date)
        if let hour { parts.hour = hour }
        if let minute { parts.minute = minute }
        return clamp(calendar.date(from: parts) ?? date, to: range)
    }

    /// True when any moment of the day starting at `dayStart` is inside `range`.
    static func dayAllowed(_ dayStart: Date, calendar: Calendar, range: ClosedRange<Date>?) -> Bool {
        guard let range, let end = calendar.date(byAdding: .day, value: 1, to: dayStart) else { return true }
        return end > range.lowerBound && dayStart <= range.upperBound
    }

    /// The days shown for the month of `month`: leading blanks (nil) then each day's start.
    static func grid(month: Date, calendar: Calendar) -> [Date?] {
        guard let interval = calendar.dateInterval(of: .month, for: month),
              let count = calendar.range(of: .day, in: .month, for: month)?.count else { return [] }
        let lead = (calendar.component(.weekday, from: interval.start) - calendar.firstWeekday + 7) % 7
        return Array(repeating: nil, count: lead) + (0..<count).map { calendar.date(byAdding: .day, value: $0, to: interval.start) }
    }
}

private struct GuDuuCalendarCard: View {
    @Binding var selection: Date
    let range: ClosedRange<Date>?
    let calendar: Calendar
    @State private var month: Date

    init(selection: Binding<Date>, range: ClosedRange<Date>?, calendar: Calendar) {
        _selection = selection
        self.range = range
        self.calendar = calendar
        _month = State(initialValue: calendar.dateInterval(of: .month, for: selection.wrappedValue)?.start ?? selection.wrappedValue)
    }

    private var weekdays: [String] {
        let symbols = calendar.veryShortStandaloneWeekdaySymbols
        let first = calendar.firstWeekday - 1
        return Array(symbols[first...] + symbols[..<first])
    }

    var body: some View {
        VStack(spacing: 10) {
            HStack {
                Text(month.formatted(Date.FormatStyle(locale: calendar.locale ?? .current, calendar: calendar, timeZone: calendar.timeZone).year().month(.wide)))
                    .font(.system(size: 14, weight: .semibold))
                Spacer()
                step("chevron.left", -1)
                step("chevron.right", 1)
            }
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 2), count: 7), spacing: 2) {
                ForEach(Array(weekdays.enumerated()), id: \.offset) { _, symbol in
                    Text(symbol).font(.system(size: 11)).foregroundStyle(TerminalTheme.secondary).frame(height: 22)
                }
                ForEach(Array(GuDuuDateMath.grid(month: month, calendar: calendar).enumerated()), id: \.offset) { _, day in
                    if let day { dayCell(day) } else { Color.clear.frame(height: 32) }
                }
            }
        }
        .padding(14)
        .frame(width: 284)
    }

    private func step(_ symbol: String, _ months: Int) -> some View {
        let target = calendar.date(byAdding: .month, value: months, to: month) ?? month
        let allowed = GuDuuDateMath.grid(month: target, calendar: calendar).compactMap { $0 }
            .contains { GuDuuDateMath.dayAllowed($0, calendar: calendar, range: range) }
        return Button { month = target } label: {
            Image(systemName: symbol).font(.system(size: 12, weight: .semibold)).frame(width: 28, height: 28)
        }
        .buttonStyle(.plain).foregroundStyle(TerminalTheme.ink).disabled(!allowed).opacity(allowed ? 1 : 0.3)
    }

    private func dayCell(_ day: Date) -> some View {
        let selected = calendar.isDate(day, inSameDayAs: selection)
        let today = calendar.isDateInToday(day)
        let allowed = GuDuuDateMath.dayAllowed(day, calendar: calendar, range: range)
        return Button {
            selection = GuDuuDateMath.combine(day: day, time: selection, calendar: calendar, range: range)
        } label: {
            Text("\(calendar.component(.day, from: day))")
                .font(.system(size: 13, weight: selected || today ? .semibold : .regular).monospacedDigit())
                .foregroundStyle(selected ? TerminalTheme.buttonInk : today ? TerminalTheme.accent : TerminalTheme.ink)
                .frame(maxWidth: .infinity, minHeight: 32)
                .background(selected ? TerminalTheme.button : .clear, in: RoundedRectangle(cornerRadius: 8))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!allowed).opacity(allowed ? 1 : 0.3)
        .accessibilityLabel(day.formatted(GuDuuDateMath.style(calendar, date: .long, time: .omitted)))
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

private struct GuDuuTimeCard: View {
    @Binding var selection: Date
    let range: ClosedRange<Date>?
    let calendar: Calendar

    var body: some View {
        let hour = calendar.component(.hour, from: selection)
        let minute = calendar.component(.minute, from: selection)
        HStack(spacing: 6) {
            column(0..<24, selected: hour) { GuDuuDateMath.setting(hour: $0, of: selection, calendar: calendar, range: range) }
            Rectangle().fill(TerminalTheme.border).frame(width: 1)
            column(0..<60, selected: minute) { GuDuuDateMath.setting(minute: $0, of: selection, calendar: calendar, range: range) }
        }
        .padding(8)
        .frame(width: 168, height: 232)
    }

    private func column(_ values: Range<Int>, selected: Int, candidate: @escaping (Int) -> Date) -> some View {
        ScrollViewReader { proxy in
            ScrollView(showsIndicators: false) {
                LazyVStack(spacing: 2) {
                    ForEach(values, id: \.self) { value in
                        let date = candidate(value)
                        // A value is usable only if the clamped result really has it.
                        let allowed = calendar.component(values.count == 24 ? .hour : .minute, from: date) == value
                        Button { selection = date } label: {
                            Text(String(format: "%02d", value))
                                .font(.system(size: 14, weight: value == selected ? .semibold : .regular).monospacedDigit())
                                .foregroundStyle(value == selected ? TerminalTheme.buttonInk : TerminalTheme.ink)
                                .frame(maxWidth: .infinity, minHeight: 30)
                                .background(value == selected ? TerminalTheme.button : .clear, in: RoundedRectangle(cornerRadius: 7))
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain).disabled(!allowed).opacity(allowed ? 1 : 0.3).id(value)
                    }
                }
            }
            .onAppear { proxy.scrollTo(selected, anchor: .center) }
        }
    }
}
