---
version: 1
slug: "src-em-health-page-py"
primary_target: "src/em/health/page.py"
related_targets: ["src/em/plan/page.py","src/em/compare/vp_page.py"]
---

# Surface: team health dashboard (with planning and VP pages in the same world)

Scope: the three generated pages (dashboard, planning, VP comparison). Mode: Operate.
Audience and job: the team's engineering manager in a weekly review: what is wrong now, what changed since last week, project dates; find any area in one move.
Constraints: no per-person data; light and dark mode; generated self-contained HTML; status never by colour alone.
Chosen direction: Track and Trigger (impeccable’s pick), steered by the user: aubergine shell (#3b2340) instead of navy; large titles and type and generous negative space from Weekly Outlook and Terminal Wayfinding. Approved prototype: the aubergine dashboard proposal.
Unresolved: per-retro health checks sit one point per retro in the last columns, not under their exact weeks.

## Direction contract

THESIS: Every metric is a vital sign on one shared observation sheet: the same week columns, graded zone bands behind every line, a trigger score per area. It refuses the card-grid analytics dashboard and the stacked-tile page.
OWN-WORLD: Chart-paper white sheet on a warm ground; graded zone tints (pale amber watch, deeper amber, red trigger) behind every row; an aubergine shell rail (#3b2340); score boxes as the one boxed element; Atkinson Hyperlegible Next at large display sizes for area titles and the verdict, tabular figures everywhere.
STORY: The manager reads the verdict, sees which areas trigger in the rail, scans each area's rows across the same weeks to see what moved, and jumps to any area from the rail.
FIRST VIEWPORT: Left rail (300px, shell colour): team, page links (to sibling pages whose URL is set), verdict, seven areas each with a trigger score box and a "new" tag when an area turned red or yellow this period. Work area: the verdict in a large title, Address first as three escalation rows, then the observation sheet's week header and the first area under a large title, with ample space between groups.
FORM: Track and Trigger, position 1 on the ordered list, picked by the user. seed:2dfd9b7b1cbff302
SIGNATURE: the shared week-column sheet with zone bands; the rail's trigger scores double as navigation and stay visible while scrolling.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
