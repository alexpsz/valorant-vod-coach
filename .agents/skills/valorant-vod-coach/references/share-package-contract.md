# Paired complete share package contract

## Applicability and compatibility: `coaching-first.v2`

Use this contract when a first-person recording and a same-match global replay are
available and the user has not explicitly requested a narrower result. This is a
complete-share export adapter over the existing `deep-dive` analysis profile, not a third
`review.report_profile` value:

- `review.json.report_profile` and the run manifest profile remain `deep-dive`;
- the frozen run configuration records
  `publication_profile: paired-complete-share`;
- the personal review, alignment manifest, and team tactical review remain
  separate evidence layers even though they are exported together;
- record `coaching-first.v2` in the internal analysis notebook and content-review
  record, not as an unsupported field in the strict legacy `review.json` schema.

The Agent edits the player reports from the assessed analysis record using
[coaching-analysis.md](coaching-analysis.md) and
[report-contract.md](report-contract.md). `render_report.py` renders the legacy
single-source internal evidence view; it is not a paired package generator.

There is no required page, board, event, or protocol count. Twelve key events and
three protocols are editorial suggestions, not acceptance targets. Select cases
that add a distinct explanation; never pad or duplicate them. The paired templates
are starting outlines whose headings may be merged, renamed, or reordered. Cover
the applicable semantic requirements below; unavailable dimensions receive a
concise boundary note rather than an empty repeated section. Preserve the complete
round ledger and all unassigned/unreviewed spans in the appendix or navigation.

Maintain labels, IDs, confidence, and full dual-clock mappings in the internal
record and share-safe appendix or collapsed HTML details. The main text explains
what happened, why it mattered, what can change, and under which conditions. Keep
uncertainty that could change the player's evaluation or action beside that
conclusion. Timecodes in case headings or captions and stable case references must
resolve to the retained evidence mapping.

## Required package contents

Use one share-safe `<match-stem>` consistently. The completed package contains all
of the following non-empty artifacts:

| Class | Required path/name |
|---|---|
| Personal Markdown | `<match-stem>_个人教练复盘_图文版.md` |
| Personal plain text | `<match-stem>_个人教练复盘_纯文字版.txt` |
| Personal Word | `<match-stem>_个人教练复盘_图文版.docx` |
| Personal PDF | `<match-stem>_个人教练复盘_图文版.pdf` |
| Team Markdown | `<match-stem>_全队战术复盘_图文版.md` |
| Team plain text | `<match-stem>_全队战术复盘_纯文字版.txt` |
| Team Word | `<match-stem>_全队战术复盘_图文版.docx` |
| Team PDF | `<match-stem>_全队战术复盘_图文版.pdf` |
| Interactive report | `<match-stem>_完整教练复盘_交互讲解版.html` |
| Figure assets | `images/` |
| Reader guide | `README.txt` |
| Payload checksums | `SHA256SUMS.txt` |
| Share archive | sibling `<match-stem>_完整教练复盘分享包.zip` containing the package root |

The package and ZIP must not contain source MKV/MP4 files, raw frame directories,
clips, extracted audio, raw transcription/diarization work files, contact sheets,
caches, QA renders, run logs, catalog data, absolute source paths, or other
internal working artifacts. Source media stays external and immutable. A short
confirmed, user-approved communication excerpt may appear in the reports without
including its raw transcript file.

`images/` contains only report figures referenced by at least one delivered
MD, DOCX, PDF, or HTML artifact. Every reference must resolve by a relative path;
every included image must have a reading purpose and a checksum.

## Personal report: required content checklist

The edited Markdown is the export source for TXT, DOCX, and PDF. Cover the
following meanings in a readable structure; the list is not a heading sequence.
Use the appendix for complete navigation and internal-method detail:

1. title and match card: map, score, side/agent when observed, material roles, and
   analysis date;
2. executive summary: one-sentence verdict, strengths, and no more than three
   evidence-ranked priorities;
3. coaching verdict: decision, execution, outcome, and information-bound judgment
   kept distinct;
4. source, map, and evidence boundaries, including mixed-audio and patch/version
   unknowns;
5. method and coverage: independent 1 FPS indexes, reviewed-node counts, dense and
   native tiers, and semantic alignment method;
6. complete round ledger with score progression, independent live/replay windows,
   coverage state, and evidence/alignment IDs for every round or unassigned span;
7. selected paired cases that each teach a distinct decision or execution lesson;
8. duel and mechanics details, separating what 4/8 FPS supports from native-frame
   questions;
9. map-specific conclusions: identify the map from the persistent HUD minimap;
   only after identity is confirmed may observed site geometry support tactical
   analysis;
10. patterns with opportunity population, supporting rounds, counterexamples, and
    alternative explanations;
11. strengths plus reusable positive and negative templates;
12. prioritized training plan with drill, observable metric, dose, and stop/upgrade
    rule;
13. next-match checklist and lightweight tracking metrics;
14. unresolved questions and exact native-frame windows still required;
15. share-safe evidence index and reproducibility summary using IDs, local
    timecodes, and fingerprints without internal paths.

For each paired key event, retain the following in the linked internal record and
share-safe evidence appendix. Present the causal story in the main text without
repeating all fields:

- stable event, round, alignment, and evidence IDs;
- separate first-person and replay source-local windows;
- a causal action chain with source timecodes and claim labels; four to eight
  nodes may help drafting but are not a quota;
- the frozen or explicitly reconstructed live-information assessment: `当时可知`,
  `当时不可知`, plausible belief, and initial
  decision/execution/outcome judgment;
- the replay-observed actual state and replay effect: `CONFIRMS`, `REFINES`,
  `CONTRADICTS`, or `NO_CHANGE`;
- one information-bound classification from the paired-alignment contract;
- the coaching correction, next action, alternative explanation, and evidence
  limitation;
- a figure and caption when a coaching board materially improves the explanation.

The player-facing case presents the live information and initial judgment before
the replay update, explains the decision turn and feasible alternative, and keeps
consequential uncertainty visible. A short case reference and source timecodes
lead to the supporting record. These constraints survive any editorial reordering.

## Team report: required content checklist

The team report reuses accepted paired evidence without turning into five individual
grades. Explain resource allocation, routes, utility interaction, opponent response,
and round-to-round causes. Personal case text is cross-referenced where useful;
team cases must add a distinct explanation. Cover these applicable meanings:

1. title, match card, and team-level executive summary;
2. scope, material, information, audio, and replay boundaries;
3. confirmed map identity, side, observed composition/resources, and
   map-specific structural model;
4. complete round ledger and score/half/phase transitions;
5. evidence-dependent team key-event explanations tied to the paired event IDs;
6. attack entry, space-taking, and follow-up structure;
7. defensive hold, rotation, retake, and site-allocation structure;
8. spacing, trade reachability, sight-line ownership, and casualty network;
9. utility layering, resource sequencing, and objective timing;
10. post-plant, clutch, save, and conversion decisions where assessed;
11. communication and role execution only to the level supported by confirmed
    audio/speaker evidence;
12. team strengths, failed structures, opportunity denominators, and retained
    counterexamples;
13. a small evidence-supported set of operational team protocols, each with
    trigger, owner, response, fallback, measurable success condition, and
    stop/upgrade condition; three is an editorial suggestion, not a quota;
14. team practice/scrim plan with dose and review metric;
15. next-match team checklist;
16. share-safe paired evidence index and unresolved questions.

Every substantive team claim remains mapped to `OBSERVED`, `INFERRED`, or
`UNVERIFIED`, one or both source-local windows, and evidence IDs in the internal
record and share-safe appendix. The main text must preserve consequential
uncertainty. A replay position establishes world state, not player knowledge or
what the team said.

## Format-specific requirements

### TXT, DOCX, and PDF

- The TXT is a UTF-8 plain-reading version of its MD counterpart. It preserves
  substantive explanations, consequential uncertainty, case timecodes, captions,
  and the share-safe evidence appendix. It may omit image embedding and Markdown
  syntax; do not reinsert internal labels and IDs into every paragraph.
- DOCX and PDF preserve the MD's substantive content and embed the coaching
  figures. Rendering must not create clipped text, broken characters, split table
  rows, missing repeated table headers, orphaned headings, or separated
  figure/caption/evidence units.
- Ordered lists restart for each independent action chain, protocol, checklist, or
  drill. Figure numbers follow reading order without gaps. Layout determines page
  count; never add filler to hit a target.

### Interactive dual-player HTML

The HTML must work offline with no network call or upload. Because source media is
excluded, provide two local file selectors labelled `第一视角` and `全局回放`.
Keep the players' clocks independent. Each paired event stores an explicit live
timecode and replay timecode. It may expose two independent jump controls or one
paired button that seeks each player to its own stored time; do not implement a
fixed-offset seek lock. The page remains readable before videos are selected and includes:

- personal and team summaries;
- complete round/event navigation;
- frozen or explicitly reconstructed live-information assessment before the replay update;
- collapsed case details with evidence labels, alignment confidence, replay effect,
  and independent source windows; consequential uncertainty also remains visible
  in the main explanation;
- relative links to all required coaching images; any optional document links
  must resolve inside the package;
- a clear statement that selecting a local file never uploads it.

Test both file selectors, independent seeking, keyboard navigation, responsive
layout, missing-file behavior, and operation with network access disabled.

## Figure contract

- Use the smallest board that makes the causal relationship legible; do not force a
  fixed figure count. Prefer 2-6 panels. Eight panels are acceptable only when HUD
  values and per-panel captions remain readable at normal page zoom.
- Label each panel `LIVE` or `REPLAY` and show its source-local timecode. Map its
  panel/case reference to stable evidence/frame IDs in the share-safe appendix;
  raw IDs need not clutter the image. Never imply a fixed cross-source offset.
- Annotate the relationship that teaches the case: player positions, blocked
  sight lines, the relevant route, resource window, or a feasible alternative.
  Distinguish observed marks from proposed alternatives. A screenshot or map
  identity board alone does not explain a tactical decision.
- Captions state what is visible, what is inferred, and what the board cannot prove.
  Do not use a board title such as `fig07` or expose frame paths.
- Keep a figure, its numbered caption, its evidence-frame summary, and its extended
  explanation in one reading unit whenever possible. Do not strand a figure note
  at the top of the next page.
- The reports use continuous reading-order figure numbers. Reuse of one panel in a
  comparison board is permitted only when the caption makes the purpose explicit.

## README and checksum contract

`README.txt` contains:

1. package purpose and a short result summary;
2. map, score, analysis date, and material roles without absolute paths;
3. which file to open for personal, team, print, plain-text, and interactive use;
4. how to select the two external recordings in the offline HTML;
5. the independent-clock explanation and how to find the evidence appendix;
6. material, audio, speaker, patch/version, and coverage limitations;
7. privacy/redaction statement and confirmation that source media is excluded;
8. file inventory plus SHA-256 verification instructions.

`SHA256SUMS.txt` is UTF-8 and lists every file inside the package except itself in
lexicographic relative-path order as `<lowercase-sha256> *<forward/slash/path>`.
Generate it only after all payload files are final. The sibling ZIP contains the
unchanged package tree, including `SHA256SUMS.txt`; record the ZIP hash in the local
catalog/latest-deliverable record rather than attempting to include the ZIP in its
own checksum file.

## Release gates

The source/coverage/evidence gates must pass before a new analysis record is marked
`ANALYZED`. The applicable content and export gates must pass before a new
`coaching-first.v2` ZIP is called complete or marked `LOCAL_READY`. A historical
package may retain its old acceptance and hashes, but its prior structural or
visual checks do not establish a pass under these new content rules.

### 1. Source, coverage, and catalog gate

- Both external sources match the recorded path, size, and modification time and
  have explicit `LIVE_FIRST_PERSON` / `REPLAY_GLOBAL_INFORMATION` roles.
- Both sources have independent 1 FPS indexes with every requested source second
  accounted for by actual PTS or a documented decode gap. The Agent, not merely a
  script, has reviewed every locator node in batches.
- The complete round ledgers and semantic round/event alignment manifest exist.
  No fixed offset is stored or used.
- The run records `profile: deep-dive`,
  `publication_profile: paired-complete-share`, the config hash, source
  fingerprints, and report/package hashes.

### 2. Evidence and hindsight gate

- First-person judgments were frozen before hidden replay review, or the review
  explicitly records prior replay exposure and labels the live-information pass a
  reconstruction. Do not claim a blinded freeze after that exposure. In both cases,
  preserve the player's live information boundary and distinguish the replay update.
- Every substantive claim maps to a claim label, source-local millisecond window,
  and evidence ID in the internal record; share-safe case references resolve to
  those facts. Paired conclusions retain alignment IDs and both clocks when mapped.
- Case selection adds explanatory value without a count quota. The complete
  candidate/review-set denominator is retained, and patterns have multi-round
  support plus searched counterexamples.
- A missing window or unreviewed source interval that could change a main
  recommendation triggers the gap-disposition process in `coaching-analysis.md`.
  It must not be presented as inherently missing source material.
- Native-frame conclusions use actual PTS and at most five seconds of source; all
  unsupported sub-second, audio, speaker, input, network, or patch claims remain
  `UNVERIFIED` or are omitted.

### 3. Manual tactical content review

Use the content-review procedure in `coaching-analysis.md` against the exact final
report, caption, and HTML payload hashes. Record separate `PASS`, `REVISE`, or
`UNVERIFIED` judgments for factual consistency, explanation validity, and teaching
usability, with concrete reasons and unresolved corrections. Check identities,
weapons, kill attribution, skill/resource states, and material uncertainty across
personal/team prose and captions. Check map/composition/time/resource constraints
and whether the reader can state a trigger and an actionable change.

This is an Agent/human content review, not a machine semantic validator. `REVISE`
or `UNVERIFIED` is not a new-content pass. Resolve or narrow the affected claim
and review the changed payload again before promoting its readiness.

### 4. Artifact and link gate

- Every required artifact class exists, is non-empty, opens successfully, and
  contains the required semantic coverage for its format.
- MD/HTML image and document links resolve inside the package; no missing or unused
  image remains in `images/`.
- Personal, team, TXT, DOCX, PDF, and HTML variants agree on map, score, event IDs,
  verdicts, timecodes, evidence labels, and unresolved boundaries.

### 5. Visual and interaction QA gate

- Render and visually inspect every DOCX and PDF page. Confirm no truncation,
  overflow, blank content page, broken table continuation, tiny critical HUD,
  orphaned figure note, discontinuous figure number, or global ordered-list carryover.
- Open the HTML with network disabled and exercise both local selectors, independent
  event jumps, navigation, and narrow/wide layouts.

### 6. Privacy gate

- No artifact exposes an absolute path, Windows username, internal run directory,
  hidden document property, contact-sheet path, or source fingerprint that the
  reader does not need.
- Default-redact real names, chat, account identifiers, and speaker identity.
  Retaining an in-game handle or audible/transcribed speech requires explicit user
  approval recorded outside the share package; the README states what was retained.
- Strip unnecessary image/document metadata and inspect screenshots for private
  overlays. Mixed audio requires traceable original-window human confirmation or
  independently validated inferred attribution before a named claim is eligible.
  Automatic targets stay inferred in any assessment they affect. Keep a share-safe
  claim/segment/anchor mapping without raw audio, transcripts, embeddings, private
  source paths or calibration artifacts. Preparation consent for match-local
  matching does not authorize public names, speech or voiceprint distribution.

### 7. Checksum, archive, and final catalog gate

- Recompute and verify `SHA256SUMS.txt`, then inspect the ZIP member list for the
  exact allowlisted package tree and verify extraction against the checksum file.
- The ZIP contains no source media or working artifact and opens without repair.
- After the analysis evidence gates pass, update the matching analysis entries to
  `ANALYZED`. Only after all package gates pass, update
  `latest_deliverable.status` to `LOCAL_READY` and record its hashes. On failure,
  retain the corresponding analysis or deliverable `IN_PROGRESS`/`HOLD_*` state
  and do not represent the package as complete.

## Scope of `validate_share_package.py`

Run this lightweight structural check on the final ZIP. It checks file roles,
selected forbidden paths/media, image references, recognizable HTML controls and
non-negative dual timestamps, and payload checksums. Its `PASS` is only a
structural result. It does not inspect gameplay, judge report meaning, verify
cross-report facts or semantic completeness, render pages, or execute the HTML to
prove seeking, offline behavior, or absence of uploads. Those remain separate
content, visual, interaction, and privacy gates above. Existing packages may keep
passing this check without acquiring `coaching-first.v2` content acceptance.
