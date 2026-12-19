// OpenDefence's template for ATAK plugin user manuals, used by tpp-manual (manual.py) in place of the ATAK SDK's.
// It has the functions a plugin's usermanual.typ calls (userguide, tak-slide, tak-title-slide, contents-slide), so a
// manual written for the SDK's template compiles unchanged, and the same layout: 16:9 pages, title page, contents page,
// accent rule above each heading, page number bottom right. Theme from docs.opendefence.fi: colours, Inter and
// JetBrains Mono, the OD logo. Written from scratch; nothing is copied from the SDK's template. tpp-manual copies it,
// od-logo.svg, od-title-bg.jpg and fonts/ next to usermanual.typ and compiles with Typst 0.13 and no system fonts.

// Theme (docs.opendefence.fi, dark theme variables)
#let od-bg = rgb("#161416")        // --od-bg
#let od-brand = rgb("#4b1d3a")     // --od-brand, logo background
#let od-accent = rgb("#823553")    // --od-accent, heading text on white
#let od-pink = rgb("#de6ca6")      // --primary / --od-eyebrow
#let od-text = rgb("#f3eff2")      // --od-text, text on dark
#let od-muted = rgb("#a49ca2")     // --od-text-muted
#let od-ink = rgb("#1f1d1f")       // body text on white (--od-surface)
#let od-rule = rgb("#e3dde1")      // light rule for tables

#let accent_color = od-pink        // same name as in the SDK template

#let od-sans = ("Inter",)
#let od-mono = ("JetBrains Mono",)

// One slide = one 16:9 page; long content flows onto the next page.
#let slide(body) = page(body)

#let tak-slide(title: [], body) = slide(body)

// Title page: dark, contour background, OD logo where the SDK template has the TAK shield.
#let tak-title-slide(
  plugin-name: [],
  plugin-version: [],
  platform: [],
  platform-version: []) = {

  page(
    margin: 0pt,
    fill: od-bg,
    background: image("od-title-bg.jpg", width: 100%, height: 100%, fit: "cover"),
    footer: none,
  )[
    #set text(font: od-sans, fill: od-text)
    #set par(justify: false)
    #place(left + horizon, dx: 9%, context {
      // Eyebrow above and version lines below the name; the name itself is centred on the logo.
      let eyebrow = if platform != [] and platform != none {
        text(font: od-mono, weight: "semibold", size: 11pt, fill: od-pink, tracking: 0.22em,
          upper[#platform plug-in user guide])
      }
      // "OD Navigation" -> two lines: "OpenDefence" white, "Navigation" pink, as in the OpenDefence banner.
      let name = if type(plugin-name) == str { plugin-name } else { none }
      let title = if name != none and name.starts-with("OD ") {
        [OpenDefence \ #text(fill: od-pink)[#name.slice(3)]]
      } else { plugin-name }
      let title-block = text(size: 40pt, weight: "extrabold", tracking: -0.02em, top-edge: "cap-height",
        par(leading: 0.28em, justify: false, title))
      let details = {
        set text(size: 12pt, fill: od-muted)
        [Plug-in Version: #plugin-version]
        if platform-version != [] and platform != [] [ \ #platform #platform-version]
        [ \ #datetime.today().display("[day] [month repr:long] [year]")]
      }
      let gap-above = 8pt
      let gap-below = 26pt
      let h-top = if eyebrow != none { measure(eyebrow).height + gap-above } else { 0pt }
      let h-bottom = measure(details).height + gap-below
      // Pad the shorter side so that the name sits on the logo's centre line.
      let pad-top = calc.max(0pt, h-bottom - h-top)
      let pad-bottom = calc.max(0pt, h-top - h-bottom)
      grid(
        columns: (auto, auto),
        column-gutter: 30pt,
        align: horizon,
        image("od-logo.svg", width: 118pt),
        stack(
          v(pad-top),
          if eyebrow != none { eyebrow },
          if eyebrow != none { v(gap-above) },
          title-block,
          v(gap-below),
          details,
          v(pad-bottom),
        ),
      )
    })
  ]
}

#let contents-slide() = {
  set align(center)
  set page(header: align(center, underline(stroke: 1.2pt + od-pink, offset: 4pt,
    text(size: 24pt, weight: "bold", fill: od-accent)[Contents])))
  grid(columns: (1fr, 1.4fr, 1fr), [], align(left, outline(title: none)), [])
}

#let userguide(
  plugin-name: [],
  platform: [],
  platform-version: [],
  plugin-version: [],
  doc) = {

  set page(paper: "presentation-16-9")
  set text(font: od-sans, size: 10.5pt, fill: od-ink, lang: "en", region: "gb")
  set par(justify: true)
  set strong(delta: 200)
  set table(stroke: (x, y) => (bottom: 0.4pt + od-rule), inset: (x: 6pt, y: 4pt))
  set list(marker: text(fill: od-pink)[•])
  show raw: set text(font: od-mono)
  set enum(numbering: n => text(fill: od-accent, weight: "semibold")[#n.])

  // Heading as in the SDK template: accent rule above, underlined heading text in the accent colour.
  show heading: it => block(above: 1.1em, below: 0.7em, {
    line(length: 100%, stroke: 0.8pt + od-pink)
    v(-0.2em)
    set text(fill: od-accent, weight: "semibold", size: if it.level == 1 { 1.25em } else { 1.05em })
    underline(stroke: 0.6pt + od-pink, offset: 2.5pt, it.body)
  })

  tak-title-slide(
    plugin-name: plugin-name,
    plugin-version: plugin-version,
    platform-version: platform-version,
    platform: platform,
  )

  contents-slide()

  set page(header: none, footer: context [
    #set align(right)
    #set text(9pt, fill: od-muted)
    #counter(page).display("1 / 1", both: true)
  ])

  doc
}
