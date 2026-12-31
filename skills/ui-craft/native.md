# Native Mac and iOS: the floor and the capture commands

Reference for the `ui-craft` skill. SwiftUI first; AppKit or UIKit where the project already uses it.

## The floor, both platforms

- **System first.** Semantic colors (`.primary`, `.secondary`, `Color(.systemBackground)`, the
  accent color), SF Symbols, system materials, standard controls. A custom control needs a reason.
- **Text styles, not point sizes:** `.font(.body)`, `.headline`, `.caption`. Text must survive the
  largest Dynamic Type size and a long German string: no fixed heights around text, no truncation
  of the one thing the screen is for.
- **Dark mode, increased contrast and reduced motion all work.** Read
  `@Environment(\.accessibilityReduceMotion)` before any authored animation.
- **Every icon-only control has an `.accessibilityLabel`.** VoiceOver order follows the screen.
- **States:** loading, empty and error exist. `ContentUnavailableView` for empty and error.
- **Spacing** on the 4-point grid; default stack spacing and system padding before custom numbers.

## iOS and iPadOS

- Targets 44×44 pt. Respect safe areas. Primary actions within reach of a thumb.
- Standard navigation: `NavigationStack`, sheets with detents, swipe back never blocked. No custom
  back button.
- iPad: the layout uses the width (`NavigationSplitView`), it is not a stretched phone.
- Haptics for a confirmed action only.

## macOS

- A Mac app is not a big iPhone app. Controls at Mac size, dense where the work is dense, no
  full-width buttons, no bottom tab bar.
- The window resizes, has a sensible minimum size and remembers its frame. Sidebar and toolbar are
  the system ones (`NavigationSplitView`, `.toolbar`).
- **Every main action is in the menu bar with a keyboard shortcut** (`.commands`,
  `.keyboardShortcut`). Settings live in a `Settings` scene (⌘,).
- Hover and focus states on pointer targets. Content text is selectable. Drag and drop where a
  person would expect it. Right-click offers the actions of the thing under the pointer.

## Build, launch, capture

A Simulator build needs no signing; in a contained session a signed build goes through
`corral release` (the `containment` skill).

```bash
xcrun simctl list devices available                      # pick a device name that exists
xcodebuild -scheme APP -destination 'platform=iOS Simulator,name=DEVICE' \
  -derivedDataPath build CODE_SIGNING_ALLOWED=NO build
xcrun simctl boot "DEVICE"                               # an error "already booted" is fine
xcrun simctl install booted build/Build/Products/Debug-iphonesimulator/APP.app
xcrun simctl launch booted BUNDLE.ID
xcrun simctl io booted screenshot shots/light.png
xcrun simctl ui booted appearance dark                   # then capture again
xcrun simctl ui booted content_size accessibility-extra-large   # then capture again
xcrun simctl ui booted appearance light                  # put both back when done
xcrun simctl ui booted content_size large
```

macOS:

```bash
xcodebuild -scheme APP -derivedDataPath build build
open build/Build/Products/Debug/APP.app
screencapture -x shots/mac.png      # the whole screen; needs Screen Recording permission
```

Where `screencapture` is refused, look through the `computer-use` skill, or ask the project's
snapshot tests for the image. A capture of the wrong screen or of a launch screen is not evidence.

## What to capture

The changed screen: light, dark, and the largest text size. For a list: zero rows, one row, many
rows. Give the `ui-reviewer` agent the paths; it reads images.
