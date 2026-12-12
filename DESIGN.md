---
version: alpha
name: Apple
description: Apple.com visual language — SF Pro, binary black/#f5f5f7 sections, single Apple Blue accent, pill CTAs, frosted nav glass.
colors:
  primary: "#1d1d1f"
  secondary: "#6e6e73"
  tertiary: "#0071e3"
  neutral: "#f5f5f7"
  canvas: "#000000"
  surface-light: "#fbfbfd"
  link: "#0066cc"
  link-on-dark: "#2997ff"
typography:
  display-hero:
    fontFamily: "SF Pro Display, system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: 56px
    fontWeight: 600
    lineHeight: 1.07
    letterSpacing: "-0.28px"
  section-heading:
    fontFamily: "SF Pro Display, system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: 40px
    fontWeight: 600
    lineHeight: 1.1
    letterSpacing: "-0.2px"
  tile-heading:
    fontFamily: "SF Pro Display, system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: 28px
    fontWeight: 400
    lineHeight: 1.14
    letterSpacing: "0.196px"
  body-md:
    fontFamily: "SF Pro Text, system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: 17px
    fontWeight: 400
    lineHeight: 1.47
    letterSpacing: "-0.374px"
  caption:
    fontFamily: "SF Pro Text, system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.43
    letterSpacing: "-0.224px"
  micro:
    fontFamily: "SF Pro Text, system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.33
    letterSpacing: "-0.12px"
rounded:
  sm: 8px
  md: 11px
  lg: 12px
  pill: 980px
spacing:
  xs: 8px
  sm: 16px
  md: 24px
  lg: 48px
components:
  button-primary:
    backgroundColor: "{colors.tertiary}"
    textColor: "#ffffff"
    rounded: "{rounded.sm}"
    padding: "8px 15px"
  button-primary-hover:
    backgroundColor: "{colors.tertiary}"
    textColor: "#ffffff"
    rounded: "{rounded.sm}"
    padding: "8px 15px"
  link-pill:
    backgroundColor: "{colors.surface-light}"
    textColor: "{colors.link}"
    rounded: "{rounded.pill}"
    padding: "8px 22px"
  nav-glass:
    backgroundColor: "{colors.canvas}"
    textColor: "#f5f5f7"
    rounded: "{rounded.sm}"
    padding: "0px"
  card-light:
    backgroundColor: "{colors.surface-light}"
    textColor: "{colors.primary}"
    rounded: "{rounded.lg}"
    padding: "24px"
---

## Overview

Apple's web design is controlled minimalism: vast solid fields (pure black or
`#f5f5f7`), a single chromatic accent (Apple Blue `#0071e3`) reserved only for
interactive elements, SF Pro type set tight at every size, and the signature
980px pill CTA. The interface retreats so the content is the product. This
app applies that language to a data-dense tool: light `#f5f5f7` canvas for
scanning, a black hero band for the headline moment, frosted nav glass.

## Colors

- **Apple Blue (#0071e3):** the ONLY accent — primary buttons, focus rings,
  active states. Never decorative fills.
- **Link Blue (#0066cc)** on light, **Bright Blue (#2997ff)** on black.
- **Near-black (#1d1d1f)** primary text; **secondary gray (#6e6e73)** and
  `rgba(0,0,0,0.48)` for tertiary/disabled.
- **Light Gray (#f5f5f7)** page canvas; **Pure Black (#000000)** hero band.
- No gradients, textures, or additional hues. Ever.

## Typography

- SF Pro Display at 20px+ (600 weight, line-height 1.07–1.14, negative
  tracking); SF Pro Text below 20px (17px body, line-height 1.47,
  letter-spacing -0.374px).
- Negative letter-spacing at ALL sizes. Weights 300–700 only; 700 is rare.
- Headlines center; body copy left-aligned.

## Layout

- Max content width ~980–1120px, centered; full-width color sections.
- 8px base spacing scale, dense micro-steps (2–24px).
- Vertical rhythm from alternating section backgrounds, not borders.
  Apple cards have no visible borders; separation is space + surface tone.

## Elevation & Depth

- Nav glass: `rgba(0,0,0,0.8)` + `backdrop-filter: saturate(180%) blur(20px)`,
  48px tall, 12px links — non-negotiable signature.
- One shadow only: `rgba(0,0,0,0.22) 3px 5px 30px 0px` on elevated cards.
- Focus: 2px solid `#0071e3` outline on every interactive element.

## Shapes

- Buttons 8px radius; search/filter controls 11px; cards/panels 12px max.
- Pill CTAs ("Learn more ›" style) use the full 980px radius — capsule shape.
- Circles (50%) only for round media-style controls.

## Components

- **Primary button:** `#0071e3` fill, white 17px text, 8×15px padding.
- **Pill link:** transparent/#fbfbfd, 1px `#0066cc` border, 980px radius,
  chevron `›` after the label, underline on hover.
- **Segmented control:** Apple-style grouped pill segments for sort/filter
  mode switches, `#e8e8ed` track, white selected segment.
- **Cards:** `#fff`/`#fbfbfd` on `#f5f5f7`, 12px radius, no border, soft
  single shadow when elevated. Static — interactivity lives in links inside.

## Do's and Don'ts

- Do spend the entire chromatic budget on Apple Blue; do use nav glass,
  tight tracking, pill radii, and solid section fields.
- Don't add accent colors, gradients, heavy/multiple shadows, card borders,
  weights 800–900, or wide letter-spacing.
- Don't fake the design with a generic dark dashboard theme — Apple light
  sections with a black hero band is the rhythm.
