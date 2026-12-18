# DocsDue Voice: UI brief

**Users.** Staff at accounting and CA firms collecting month-end documents from clients. The work is repetitive: one client and one period at a time, on a call, often in Hinglish. Staff glance between the client's words and a checklist. They only care about three things: what is still missing, what the agent is about to record, and whether it was recorded. Firm tools put the items waiting on someone at the top and keep an audit trail of what was asked, when, and when it arrived (TaxDome, Karbon, Suralink). Status is the core of the page, not decoration.

## Principles
1. **The checklist is the page.** It shows progress first ("Received 2 of 5 · 3 outstanding", the same words in the masthead and the Documents card), then every item with a status you can read without colour: a shape plus a word.
2. **One loud thing at a time.** Only a proposal waiting for the client's yes gets a dark, high-contrast bar. Everything else is quiet.
3. **The client approves, not a button.** The bar shows the exact read-back and says the client must say *haan* (or *nahi*). There is no click-to-confirm, which keeps the read-back and later-turn-yes guard intact.
4. **Make the call's state visible.** One labelled indicator cycles through idle, listening, thinking and speaking (a live transcript is how users know they were heard: Salesforce, Stream). Each state gets its own word and its own motion, never a generic spinner.
5. **Dense but calm.** Linear-style density with tabular numbers and short hashes in mono. Stripe-style colour: vivid but still at least 4.5:1 for text.

## Layout
- **Desktop (≥1180 px):**
  - Header: brand, client and period, Start/End call.
  - The confirm bar sits under the header and spans the page when needed.
  - Three columns: checklist (1.15fr), conversation (1fr), audit timeline (300 px, collapsible).
- **Tablet (760–1179 px, checked at 820):** two columns, with the audit trail below the checklist.
- **Phone (<760 px):** one column in this order: confirm bar, call, checklist, audit (collapsed). A sticky bottom dock holds Start/End and the mic state.
- **Big screens (checked at 1920 and 2560):** content caps at 1440 px and centres; the full-bleed topbar aligns its contents to that column. Nothing stretches.
- **Footnote:** "* Synthetic demo data. Nothing is sent." sits at the bottom of every size. A star marker after the client name points to it.

## Colour (light; dark mode mirrors it). Text contrast measured with WCAG 2.x
| Token | Hex | On | Ratio |
|---|---|---|---|
| ink / paper | #17191E | #F6F5F1 | 16.1 |
| muted | #535A66 | #FFFFFF | 6.9 |
| ledger green (primary, focus) | #0E5C47 | #FFFFFF | 7.9 |
| missing | #9A3412 | #FCEDE6 | 6.4 |
| received · review | #7C4400 | #FDF1D8 | 7.0 |
| none this period · review | #3F4A63 | #ECEFF5 | 7.7 |
| accepted / executed | #166534 | #E4F2E8 | 6.2 |
| rejected / error | #9F1239 | #FCE7EC | 6.8 |
| confirm bar text / marigold | #FFFFFF / #F2B33D | #17191E | 17.6 / 9.5 |

Dark mode statuses range from 8.0 to 9.6, and dark ink is 16.1. Non-text borders are at least 3:1 (#8C8676 is 3.6).

## Type and space (golden ratio)
- **Fonts:** system variable faces only: SF Pro on Mac, Segoe UI Variable on Windows, Roboto. No network fonts. Weights 440 / 560 / 680, with tight tracking on large sizes.
- **Type scale:** φ = 1.618 with half steps (√φ ≈ 1.272), body 14 px.
  - 11 · 14 · 17.8 · 22.6 · 36.6 px
  - Masthead headline 36.6, section titles 17.8, body 14, meta 11.
  - Line heights also follow the ratio: about 1.618 for body, 1.15 for headlines.
- **Spacing:** φ series 6 · 10 · 16 · 26 · 42 · 68 px.
- **Columns:** the checklist and call columns sit at φ : 1 (1.618fr : 1fr), with the audit rail at 300 px.
- **Numbers:** tabular numerals for counts, times and ms. Mono for hashes.
- **Masthead:** left-aligned, like a product page header rather than a centred hero.
  - A kicker: "Month-end collection · November 2026".
  - The client name as the headline, with the star marker.
  - One summary sentence that leads with the count: "Received 2 of 5 · 3 outstanding."
- **Surfaces:** three tonal layers (paper #F6F5F1 → card #FFFFFF → inset #FBFAF7). Depth comes from a hairline plus a two-step soft shadow, not glass.

## States
| State | Shown as |
|---|---|
| idle | grey dot, "Ready" |
| listening | green ring pulse, plus interim words in italics |
| thinking | three-dot ellipsis, "Thinking" |
| speaking | bars, "Agent speaking", with the mic visibly muted |
| proposed | dark bar with the read-back, "Waiting for the client: haan to record, nahi to cancel", the item row tagged *Proposed* |
| executed | the bar turns green, "Recorded", 8-character hash; the row flashes green once and shows "received · review" |
| undone | slate bar with a turn-back icon, "Undone", its own hash; the row flashes slate and reads "Undone on this call" |
| cancelled / expired | sunk grey bar with a cross, "Nothing was recorded." |
| busy (503) | amber note, clock icon, "Assistant busy" plus the server's message and `model_busy · HTTP 503` in mono |
| error | rose note, "!" icon, "No reply this turn", "Check the Audit trail before trying again." |
| settled read-back | once a proposal is resolved, its transcript bubble loses the amber "waiting" halo |

- **Screen readers:** `#status` (polite) announces call states; `#announce` (polite) reads each proposal and its outcome. "Show N earlier lines" carries `aria-expanded`.
- **Keyboard:** skip link first, then client, Start/End, transcript toggle, text box; every control shows a 2 px focus ring; Enter and Space work on all of them.
- **Motion:** only a listening ring, thinking dots, speaking bars, a 1.2 s row flash and a 0.3 s rise. Under `prefers-reduced-motion` all of it stops; the ring stays as a static outline and a changed row keeps a faint static tint.
- **Backend honesty:** a chip names the active pipeline: "Gemini Live · native audio" or "Turn-based · browser speech + Gemini". In turn-based mode a second chip says what voiced the last reply (Gemini TTS or browser voice). Blocks for the other mode stay hidden, because `[hidden]` wins over the component display rules.

## Avoid
- Purple gradients, glassmorphism, emoji, sparkle icons and "AI" badges.
- Hero banners; a warning-yellow strip on every screen (the old SYNTHETIC banner).
- Colour-only status; a confirm button that lets staff approve on the client's behalf.
- Web fonts or CDNs; dashboards of vanity charts.

Sources:
- https://help.taxdome.com/article/document-checklist-management
- https://taxdome.com/client-requests
- https://help.karbonhq.com/client-tasks/how-tos/your-clients-experience-of-client-tasks
- https://help.financial-cents.com/en/articles/4213219-client-tasks-requests
- https://suralink.com/audit
- https://linear.app/blog/how-we-redesigned-the-linear-ui
- https://stripe.com/blog/accessible-color-systems
- https://www.salesforce.com/blog/design-trust-agentforce-voice/
- https://getstream.io/chat/docs/sdk/react/ui-cookbooks/ai/voice-agent-visuals.md
- https://developers.deepgram.com/docs/browser-agent-react-ui
