# NeuralClear Design System v5 (`DESIGN.md`)

> Aesthetic Direction: **Apple Liquid Glass × Warm Natural Titanium**
> Combining visionOS / iOS Liquid Glass optical depth, Apple-grade SF/Inter + PingFang typography, warm ceramic-to-titanium alternating chapters, and NeuralClear's five tactile interactive protocol instruments.

## 1. Chromatic Architecture (Warm & Calm Multi-Act Rhythm)

| Act | Environment | Surface | Primary Ink | Secondary Ink | Optical Highlight |
| --- | --- | --- | --- | --- | --- |
| **01** | **Morning Ceramic** | `#FBFBFD` + soft champagne/ice bokeh | `#1D1D1F` | `#6E6E73` | `#0071E3` & Warm Champagne `#D49B54` |
| **02** | **Natural Titanium** | `#0B0C10` + soft aurora | `#F5F5F7` | `#A1A1A6` | Ice Blue `#64D2FF` & Pearl `#E5E5EA` |
| **03** | **Midnight Sapphire** | `#0D182C → #132544` | `#F5F5F7` | `#9EB1CC` | Cyan Prism `#70E1F5` & Mint `#5CE1B8` |
| **04** | **Silicon Darkroom** | `#0E0E11` + warm amber glow | `#F5F5F7` | `#A1A1A6` | Warm Amber `#F5B971` & Soft Coral `#FF7B72` |
| **05** | **Silver Studio** | `#F5F5F7` + Titanium Card | `#1D1D1F` | `#6E6E73` | Emerald Seal `#148560` |
| **06** | **Obsidian Studio** | `#090A0E` | `#F5F5F7` | `#86868B` | Warm Titanium Metallic Gradient |

## 2. Four-Layer Liquid Glass Recipe

1. **Transmissive Blur**: `backdrop-filter: blur(28px) saturate(185%)`.
2. **Specular Bevel Rim**: Top/left `1px` highlight (`rgba(255,255,255,0.65)` on light glass, `rgba(255,255,255,0.18)` on smoked dark glass) paired with soft ambient elevation shadow.
3. **Interactive Specular Sheen**: Pointer-tracked radial light reflection (`--gx`, `--gy`) gliding gently across glass cards.
4. **Living Backlight**: Slow, low-contrast warm-gold and sky-blue ambient orbs breathing behind glass layers so translucency always feels warm and alive.

## 3. Typography & Squircle Geometry

- **Sans**: `"Inter"`, `-apple-system`, `BlinkMacSystemFont`, `"SF Pro Display"`, `"PingFang SC"`, `"Hiragino Sans GB"`, `"Microsoft YaHei"`, sans-serif (`letter-spacing: -0.035em` on headlines; `600` semibold weight).
- **Monospace**: `"JetBrains Mono"`, `"SF Mono"`, `ui-monospace`, monospace (`font-variant-numeric: tabular-nums`).
- **Radii**: Generous continuous-feel radii (`28px` primary stages, `22px` cards, `999px` Liquid Glass capsules) — zero harsh right-angle wireframes.
