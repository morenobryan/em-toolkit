# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **Primary: the team's engineering manager, in a weekly review.** Once or twice a week, before a 1:1, retro or planning session, they open the pages to find what to act on. They look for three things: what is wrong now (which areas and metrics are red or yellow, and why), what changed since last time, and whether projects and the next sprint are on track.
- **Secondary (from the code, not confirmed as a priority):** a VP reading the team comparison page, which places the team among other teams.

## Product Purpose

em-toolkit turns a team's delivery, reliability, planning, follow-through and wellbeing data into three generated pages:

- a team health dashboard;
- a planning page with project forecasts, a sprint forecast and what-if controls;
- a VP comparison page.

Success means the manager finds what needs attention, what moved, and how projects stand without hunting through the page.

## Positioning

- **Statistical baseline:** a metric is judged against its own normal range (XmR limits from its recent history), against set limits or against DORA bands, not against a fixed target.
- **Forecasts:** they are Monte Carlo simulations that state their uncertainty ("likely by", "almost certainly by") and are backtested against past projects.
- **Comparisons:** other teams appear only as anonymised company ranges.

## Operating Context

- Pages are rebuilt on a schedule from synced data (Linear, calendars, retro health checks) by the `em` command line. A stale-data banner appears when a sync or build is missed.
- Each page carries its own data timestamps.
- The planning page has interactive what-if controls whose state lives in the page address so it can be shared.

## Capabilities and Constraints

- Generated, self-contained HTML (Python templates, inline SVG charts, one small inline script per page). The one external resource is a Google Fonts stylesheet; pages read the same with the system-font fallback.
- Terminology in use:
  - areas: Delivery, Reliability, Planning, Follow-through, Wellbeing, Developer experience, Culture;
  - statuses: Red, Yellow, Green, Grey (not enough data);
  - "Address first", "normal range", "health check", "MVP", "cut line", "what-if".
- Teams can configure their own areas and metrics, so names and counts vary.
- Binding: **no per-person data**. Everything is team-level and never names or ranks individuals.
- Binding: **light and dark mode** both work, following the system setting.
- Not binding (the user left these open): the current static-artifact publishing form, and the current rule that colour is used only for status.

## Evidence on Hand

- Demo data from `em demo generate` with four synthetic teams: Atlas, Borealis, Cobalt and Dune.
- Golden pages in `tests/fixtures/{health,plan,compare}/`.
- Screenshots of the current design from `scripts/page_shots.py`.
- No real customer data, testimonials or usage figures exist; none may be invented.

## Product Principles

1. Lead with what needs action; detail is available on demand, never in the way.
2. Every number says what it is judged against (normal range, limit, band, company range) and how sure it is.
3. Change over time matters as much as the current state.
4. Teams, never individuals.
5. The manager should find any area, metric or project in one move.

## Accessibility & Inclusion

- Status never relies on colour alone.
- Charts carry text alternatives.
- Text contrast is at least 4.5:1 in both light and dark mode.
- What-if controls work with the keyboard.
