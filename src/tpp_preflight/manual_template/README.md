# Manual template

OpenDefence's template for the ATAK plugin user manuals that `tpp-manual` builds (README.md, Add the user manual).
`tpp-manual` copies `formatting.typ`, `od-logo.svg`, `od-title-bg.jpg` and `fonts/` next to the plugin's
`usermanual.typ` and nothing else. `SHA256SUMS` pins every file here but itself and this README, and
`tests/test_manual.py` checks that the folder holds exactly those files.

- `formatting.typ`: written for this repository. Nothing is copied from the ATAK SDK's template.
- `od-logo.svg`: the OpenDefence logo, `icons/favicon.svg` of docs.opendefence.fi, used with permission.
- `od-title-bg.jpg`: the contour lines of docs.opendefence.fi's front page, 1920×1080.
- `fonts/Inter-*.ttf` and `fonts/LICENSE-Inter.txt`: `extras/ttf/` and `LICENSE.txt` of
  [Inter 4.1](https://github.com/rsms/inter/releases/tag/v4.1) (`Inter-4.1.zip`, sha256 `9883fdd4…b11e`).
- `fonts/JetBrainsMono-*.ttf` and `fonts/OFL-JetBrainsMono.txt`: `fonts/ttf/` and `OFL.txt` of
  [JetBrains Mono 2.304](https://github.com/JetBrains/JetBrainsMono/releases/tag/v2.304) (`JetBrainsMono-2.304.zip`,
  sha256 `6f6376c6…7bbf`).

The OpenDefence logo and the title image are not under this repository's MIT License: use them only in
OpenDefence's own manuals.

Both fonts are under the SIL Open Font License 1.1, which allows bundling them with software when their licence text
comes with them. The images' C2PA provenance blocks were removed without re-encoding them.

To change a file here, update its line in `SHA256SUMS` (`sha256sum` in this folder) in the same commit.
