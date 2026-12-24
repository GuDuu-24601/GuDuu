# Appearance, language and layout

Features (availability from the registry; the live report decides readiness):

- `settings` (available): App settings home screen.
- `appearance` (available): Interface theme: light or dark. Colours come from the skin setting when the device reports it; there are no custom fonts.
- `language` (available): App interface language.
- `sidebar` (available): Sidebar layout, collapsed or expanded.

Settings for app.set_preference (value must differ from the reported current value; a request without a value means the other value):

- `appearance`: light, dark
- `skin`: j, l, classic
- `language`: zh-Hant, en, ja, ko
- `sidebar_collapsed`: true, false

Actions: `app.open`, `app.set_preference`

A request to change or adjust the app's theme or appearance without naming a value means switching to the other theme: propose ONE app.set_preference card from the reported current appearance to the other value (light to dark, or dark to light). Do not refuse because the app is already in one theme, and do not ask which product is meant unless the conversation is clearly about another product, a web page, code or a document. Skins (colour sets, each with light and dark) exist only when the report's settings contain skin: j = Clear Blue 晴藍 (default), l = Ink 墨白, classic = Classic Green 經典綠. Answer which skin is current from the report. For a named skin propose ONE app.set_preference card with setting skin; for a request to change the skin or colours without a name, list the skins and ask which. Without skin in the report, say that only light and dark can be changed in this app version.
