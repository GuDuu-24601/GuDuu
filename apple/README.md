# GuDuu for Apple devices

The SwiftUI app for Mac, iPhone and iPad. All three are built from the same source.

## Build the Mac app

You need a Mac with Xcode 16.4 or later and an Apple developer team.

1. Open `GuDuu.xcodeproj`.
2. In the project's build settings, set `GUDUU_DEVELOPMENT_TEAM` to your team ID and
   `GUDUU_BUNDLE_ID` to an identifier of your own, such as `com.example.guduu`.
3. Choose the **GuDuu** scheme and **My Mac (Mac Catalyst)**, then run.

To check that the source compiles, no team is needed:

```bash
xcodebuild build -project GuDuu.xcodeproj -scheme GuDuu \
  -destination 'generic/platform=macOS,variant=Mac Catalyst' CODE_SIGNING_ALLOWED=NO
```

## Run the tests

```bash
bash scripts/test_ci.sh
```

This creates a new iPhone simulator, runs the tests and deletes the simulator again.

## What is different from the released app

- The app signs in to the hosted GuDuu service by default. To use your own server, choose it
  on the sign-in page.
- Push notifications, passkeys, purchases and associated domains need GuDuu's own signing
  team, so they do not work in your build.
- The built-in Gemini CLI terminal needs a bundled runtime that is not part of this source.
  The app reports it as unavailable.
- There are no ads, sponsored product cards or advertising SDK.

## Changing the project

`project.yml` is the source of `GuDuu.xcodeproj`. After editing it, run
[XcodeGen](https://github.com/yonaskolb/XcodeGen) and commit both.

The code is licensed under [AGPL-3.0-only](LICENSE). The GuDuu name and logo are not covered;
see [TRADEMARKS.md](../TRADEMARKS.md). Notices for the Swift packages are in
`GuDuu/Resources/ThirdPartyNotices.txt`.
