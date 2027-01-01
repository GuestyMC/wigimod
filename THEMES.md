# Community themes

WigiMod themes are **data-only** packages: one `theme.json` plus optional
PNG/JPEG/SVG assets. They are validated strictly on import and can be managed
from the GTK control panel's **themes** page (import `.zip` or folder, export,
duplicate, delete community themes, apply live without restarting the service).

## Package layout

A theme is a folder or a zip archive with `theme.json` at the root:

```
my-theme/
├── theme.json
├── wallpaper.jpg        # optional, referenced by "wallpaper"
└── glyphs/
    └── cpu.png          # optional, referenced by "glyphs"
```

Rules enforced by the validator:

- Paths are relative POSIX paths inside the package; `..`, absolute paths,
  backslashes and symlinks are rejected.
- Only `theme.json` and referenced `.png`, `.jpg`, `.jpeg`, `.svg` files are
  allowed. Scripts, QML, Python, HTML and unknown file types are rejected.
- Every asset file must be referenced; every referenced asset must exist.
- JSON must be valid UTF-8; SVG must be well-formed XML with no scripts, event
  handlers, `foreignObject`, images, external `href`/`url()`/CSS imports or
  remote URLs.
- Limits: 64 files, 4 MB total, 1.5 MB per asset, 64 KB `theme.json`,
  256 KB SVG, images at most 2048×2048 and 2.5 MP (PNG/JPEG must match their
  extension). Zip entries must be unencrypted and reasonably compressed.
- Unknown manifest fields and out-of-range values are rejected with a clear
  error shown in the control panel.

## `theme.json` format (version 1)

```json
{
  "format": 1,
  "name": "midnight teal",
  "author": "Your Name",
  "version": "1.0.0",
  "accent": "#1BA1E2",
  "tile_colors": {
    "cpu": "#1BA1E2",
    "gpu": "#D80073",
    "ram": "#AA00FF",
    "network": "#A4C400",
    "clock": "#FA6800",
    "media": "#A20025",
    "weather": "#00ABA9",
    "rss": "#F0A30A",
    "browser": "#0050EF"
  },
  "background_color": "#081018",
  "wallpaper": "wallpaper.jpg",
  "tile_opacity": 0.9,
  "header_size": 78,
  "font_weight": "light",
  "glyphs": {
    "cpu": "glyphs/cpu.png"
  },
  "description": "Optional short description"
}
```

| Field | Required | Notes |
|---|---|---|
| `format` | yes | Integer `1`. |
| `name`, `author` | yes | Non-empty strings, max 64 chars. Duplicate names are rejected on import. |
| `version` | yes | `1.0`, `1.0.0` or semver-like with optional suffix. |
| `accent` | yes | `#RRGGBB`; used for the single-accent theme colour and as fallback tile colour. |
| `tile_colors` | no | Map of tile id or type (`cpu`, `gpu`, `ram`, `network`, `media`, `clock`, `weather`, `rss`, `browser`, `sensor`, or a tile `id`) to `#RRGGBB`. The theme uses the colorful mode and each tile keeps an explicit per-tile `options.accent` override in `dashboard.json`. |
| `background_color` | no | `#RRGGBB`, default `#000000`. `background` is accepted as an alias. |
| `wallpaper` | no | Relative path to an optional PNG/JPEG/SVG drawn cover-style behind the tiles. |
| `tile_opacity` | no | Number `0.4`–`1.0`, default `1.0`. |
| `header_size` | no | Integer `48`–`120` px (pivot/header text size). |
| `font_weight` | no | `light`, `semilight` or `regular` (mapped to the bundled Selawik weights). |
| `glyphs` | no | Map of tile id/type to a PNG/JPEG/SVG glyph; drawn top-right of that tile. |
| `description` | no | Up to 240 chars shown in tooling. |

Built-in themes live in `themes/<id>/theme.json` and use the exact same format
(`themes/cobalt/theme.json`, `themes/colorful/theme.json`). Imported community
themes are stored under `~/.config/wigimod/themes/<id>/`.

## Applying a theme

Applying writes the resolved theme block into `dashboard.json` atomically
(`theme.preset`, `background`, `accent`, `tiles`, `tile_colors`,
`tile_opacity`, `header_size`, `font_weight`, and absolute paths for
`wallpaper`/`glyphs`). The running engine watches `dashboard.json` and applies
the presentation changes live without restarting the service; structural layout
changes still require a service restart. Existing per-tile `options.accent`
overrides remain in effect.

## Future theme store

The format is intentionally data-only so themes can be distributed from a
future store without executing code: the store only needs to serve the same
folder/zip payload, and the import validator can be pointed at downloaded
archives. A manifest index can reuse `id`, `name`, `author`, `version`,
`format`, `description` and a content hash from the same `theme.json`.
