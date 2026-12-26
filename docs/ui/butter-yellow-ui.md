# Butter-yellow interface

The UI keeps the six existing areas, with a pale butter canvas, forest-green
controls, compact experiment stages, real evidence tabs and mobile navigation.

The primary Start guided session action opens a 14-step tour across Start,
Workspace, Knowledge, Verification, Conflicts and Evaluation. Help opens a separate tour covering only the current page. The full
Start-page tour remains available independently. Session progress survives navigation and refresh. Back crosses
page boundaries, and experiment inputs/results are preserved during the tour.
The tour does not submit experiments or apply memory/conflict changes. The isolated deterministic demonstration remains at /?page=session and is
labelled separately. The tour highlights visible controls, supports Back, Next,
Skip, Escape and keyboard focus cycling, and becomes a bottom sheet on phones.

The workspace presents Prepare, Run, Review and Share stages. Advanced fixture,
agent, JSON, trace and runbook controls remain available. Beta continuation is
enabled from an applied verified report. Evidence and recommendation remain
separate from authoritative memory status. Claims are disclosed on demand.
Knowledge defaults to five rows per page. Evaluation separates learning curves
and detailed measurements from its summary.

The original transparent illustration at frontend/public/learning-illustration.png
was generated with the built-in image tool for this interface. Its prompt asked
for an editorial ink illustration of a woman at a laptop with a plant, mug, books,
and connected database/checklist symbols, in ivory, sage and forest green.
The app interface itself is React, CSS and SVG.

Validation includes the production TypeScript/Vite build, 19 helper tests,
42 responsive route/viewport combinations and 12 browser workflows using a
deterministic model with real SQLite memory and verification. These UI checks
do not assert that every lesson should be verified. The live preview uses the
configured provider and records actual outcomes. Chromium was tested. Safari
and a full screen-reader audit remain unverified.

The UI work is committed incrementally on feat/butter-yellow-ui. Backend
behavior and model configuration were not changed by this UI phase.

The Start and Workspace process diagrams animate once when visible. Arrows draw
in sequence and nodes appear from Alpha to Verify, Memory and Beta. Replay
restarts the educational animation. Reduced motion keeps the complete diagram
visible without motion. These diagrams illustrate the process, not live progress.

Knowledge rows show the title, status and View lesson control. Details remain
collapsed until selected and the selected heading can close them again. API
settings are disclosed on demand, and automatically exposed for auth errors.
Conflict filters use aligned grids with equal-height selects, an inline
current-version checkbox, and aligned Reset and Refresh buttons.
