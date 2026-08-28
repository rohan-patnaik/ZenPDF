# L021 presentation acceptance gate

Run this gate only against the exact reviewed Arch package for the implementation
commit under test. A developer build, an extracted package payload, or a successful
fullscreen request alone is not acceptance evidence.

The gate deliberately separates keyboard regression coverage from installed visual
evidence so it can preserve the user's foreground continuously:

- `MainWindowTest::presentationModeExitsWithEscape` sends real Qt F11 and Escape key
  events to an active offscreen window. It requires fullscreen entry, hidden menu
  chrome, F11 exit, Escape exit, and restored windowed chrome and dimensions.
  Companion regressions inject a configure after the former 250 ms settling point,
  exercise rapid re-entry, preserve maximized state, and require a permanently
  rejected target to stop its bounded eight-check restoration guard.
- `scripts/acceptance/l021_presentation_acceptance.py` launches only inside a private
  1280x720 headless Weston compositor. It opens a deterministic two-page PDF,
  validates it independently with qpdf and Poppler, invokes the installed
  `Presentation mode` AT-SPI action, captures the compositor framebuffer, requires
  a visible/showing 900x620 to 1280x720 to the same 900x620 frame-size transition,
  preserves the source identity and bytes, and exits cleanly.

Weston's headless backend does not expose the virtual-keyboard protocol used by
`wtype`. The required `/home/rohan/.local/bin/codex-background-launch` suppresses
fullscreen requests for its hidden host window, by design. Focusing a host window
or changing a visible workspace solely to synthesize installed F11/Escape is
forbidden. The audit therefore records that installed keyboard synthesis was
skipped; it must never misreport the AT-SPI action as keyboard evidence.

## Reproduction

After building and installing the exact reviewed package according to
[`ALPHA.md`](ALPHA.md), record its version and `/usr/bin/zenpdf` SHA-256, then use a
new private work root:

```sh
work_root=$(mktemp -d)
chmod 700 "$work_root"
python3 scripts/acceptance/l021_presentation_acceptance.py \
  --work-root "$work_root/run" \
  --expected-sha256 <installed-executable-sha256> \
  --package-archive <absolute-reviewed-package-path> \
  --expected-package-sha256 <reviewed-package-sha256> \
  --expected-package-version <exact-package-version> \
  --output "$work_root/run/audit.json"
```

The harness requires `hyprctl`, Omarchy, pacman, qpdf, Poppler, Weston, and
`weston-screenshooter`. It writes a path-redacted 0600 JSON audit, keeps the private
PNG outside the repository, caps the reviewed package at 64 MiB, the PDF at 32 KiB,
the PNG at 8 MiB, application and compositor diagnostics and package manifests at
64 KiB, and AT-SPI traversal at 512 nodes. It verifies the reviewed package hash,
requires the installed member names, types, modes, sizes, bytes, and link targets to
match that archive, and completely decodes the screenshot with PNG chunk, CRC,
termination, dimensions, and bounded image-data checks. qpdf and Poppler validate
the fixture before ZenPDF opens it. The fixture is view-only, so
dirty state, undo/redo, save/save-as, crash recovery, encrypted/restricted inputs,
and hostile parser resource limits belong to their respective matrix rows rather
than L021.

Do not promote L021 to `Verified` until the exact package identity/integrity,
retained audit and screenshot hashes, offscreen visual inspection, focused/full
tests, independent review, exact-tip CI, and foreground/workspace preservation are
all recorded.
