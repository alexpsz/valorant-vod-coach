# Review and report contract

## Current report rules: `coaching-first.v2`

Keep two views of the same assessed material. The internal analysis record retains
claim status, evidence IDs, independent source-local millisecond windows, frozen
live judgments, alignment, counterexamples, and corrections. The player report is
edited by the Agent to explain the match and teach a feasible next action. It is
not a field-by-field dump of that record.

Follow [coaching-analysis.md](coaching-analysis.md) before drafting a new player
report. Its internal `analysis-notebook.md` links accepted evidence, facts, causal
analysis, gap dispositions, and content review. It supplements the existing
evidence ledgers; it does not turn unreviewed material into accepted facts.

Keep material uncertainty beside the affected judgment in natural language. Put
most status labels, confidence values, IDs, coverage counts, and full dual-clock
mapping in the internal record and a share-safe evidence appendix or collapsed
HTML detail. Case headings or figure captions retain source timecodes and a stable
case reference that resolves to that appendix. No substantive claim may lose its
evidence mapping when the prose is edited.

Personal reports explain the focal player's information, decisions, and agent
operation. Team reports explain resource allocation, routes, utility interaction,
opponent response, and round-to-round causes. Reuse accepted facts while giving
each report a distinct teaching purpose; cross-reference a shared case instead of
copying its explanation. The paired templates are editorial starting points.
Section order, twelve key events, and three team protocols are suggestions, not
quotas. Required semantic coverage remains; complete round navigation may live in
the appendix. Do not add a section, case, or protocol merely to fill a template.

PDF, Word, boards, and interactive timelines remain optional for ordinary daily
or standalone deep-dive reviews and required under
`publication_profile: paired-complete-share`. Source video is never an export
product. A historical `LOCAL_READY` package retains its historical acceptance; it
does not acquire `coaching-first.v2` content approval without a new recorded review.

## Legacy structured evidence contract (`schema_version: 1.0.0`)

The checked-in `review.json` schema and `render_report.py` remain the supported
single-source personal evidence record and its deterministic internal Markdown
view. The renderer accepts only `daily-review` and `deep-dive`, uses their legacy
templates, and does not generate a paired share package or consume the paired
editorial templates. Its validation proves structural and evidence-reference
constraints, not tactical truth, cross-report factual agreement, or teaching
quality. Keep existing callers and their schema cardinalities compatible; do not
insert new paired fields into the strict legacy schema.

The optional `speaker_identity` extension (`valorant-speaker-identity.v1`) supports
traceable segment attribution without changing the 1.0.0 single-source review
enum or requiring a review during preparation A. It registers stable participants,
original human anchors, policy acceptance records and per-segment assignments.
A named chain's `speaker_identity_ref` must resolve; arbitrary names, missing refs,
wrong scope, overlap, game voice, unvalidated policies and model/config mismatch
fail both the renderer and corpus identity gate. See
[prepared-handoff.md](prepared-handoff.md) for mapping from frozen prep artifacts.
The evidence appendix must retain resolving identity/anchor/policy references.
Human confirmation is exact-window only; inferred target identity stays inferred.
`call.status` can be OBSERVED while the complete causal chain stays INFERRED or
UNVERIFIED. Audio content and source type remain independent of speaker identity.

The remaining schema, event-count, and deterministic-rendering details in this
document describe that legacy path. They do not require the player-facing report
to copy its labels, field order, or cardinalities. New paired analysis uses the
linked notebook and alignment layers rather than falsely claiming schema support.

This retains what made the two successful share packages useful:

- full sparse traversal followed by dense critical windows;
- exact score/cut/missing-round boundaries rather than invented continuity;
- conclusion-first causal analysis;
- source timestamps and jump-back evidence;
- sub-second mechanics only where the sampling level supports it;
- seven engagement dimensions;
- information -> call -> behavior timing;
- trade geometry and decision/execution/outcome separation;
- explicit experiment/material validity and unresolved gaps.

It also repairs what those narrative packages could not fully reproduce: the new contract retains the round ledger, complete candidate set, frozen review set, evidence-window parameters, stable ids, coverage counts, source/config fingerprints, and counterexamples.

## Authoritative files

- `schemas/review.schema.json`: portable structure and enum contract.
- `scripts/render_report.py`: additional referential, cross-count and evidence-policy gates plus deterministic Markdown rendering.
- `templates/daily-report.md`: sustainable per-match output.
- `templates/deep-dive-report.md`: optional full causal and reproducibility output.
- `templates/paired-personal-report.md` and `templates/paired-team-report.md`:
  editable complete-share report outlines for Agent drafting.
- `references/coaching-analysis.md`: current analysis and manual content-review
  requirements for `coaching-first.v2`.
- `references/share-package-contract.md`: complete paired export content and gates.
- `tests/test_report_contract.py`: positive and negative contract tests.

## Top-level `review.json`

Required fields:

| Field | Purpose |
|---|---|
| `schema_version`, `review_id`, `title`, `language`, `generated_at`, `report_profile` | Identity and rendering profile |
| `source` | Immutable absolute `source_path`, VOD id, first-person duration, video and audio semantics |
| `method` | Coarse interval, dense fps, context window, native-frame use |
| `coverage_summary` | Auditable counts and coverage status |
| `round_ledger` | Discovered round/time/outcome/assessment ledger |
| `candidate_events` | Complete candidate-selection denominator |
| `review_set` | Frozen selected/excluded/deferred partition |
| `evidence_windows` | Actually assessed windows and sampling level |
| `evidence_boundaries` | Perspective, audio, tools and missing-data limitations |
| `executive_summary` | Outcome-first result and evidence-bound main takeaway |
| `events` | Reviewed coaching event cards |
| `patterns` | At most three denominator-aware repeated patterns |
| `training_tasks` | Exactly two for daily; no more than two for deep-dive |
| `strengths` | Evidence-bound process strengths |
| `communications` | Information-call-behavior chains |
| `rubric_summary` | Seven engagement dimensions with separate coverage status |
| `score_progression` | Observed score points only; may be empty |
| `unresolved_questions` | Explicit remaining unknowns |
| `evidence_index` | Stable source-time evidence registry |
| `reproducibility` | Source/config/tool/artifact fingerprints |

## Coverage and selection ledgers

### `coverage_summary`

The summary is not free prose. The validator cross-checks:

- `candidate_event_count == len(candidate_events)`
- `review_set_count == len(review_set.selected_candidate_refs)`
- `evidence_window_count == len(evidence_windows)`
- `event_card_count == len(events)`
- `assessed_round_count` and `not_assessed_round_count` against `round_ledger`
- `coarse_observed_nodes <= coarse_expected_nodes`

`coverage_status` uses only `ASSESSED`, `PARTIALLY_ASSESSED`, `NOT_ASSESSED`. A normal daily review will usually be `PARTIALLY_ASSESSED`: the coarse pass may cover the full source while only selected dense windows are coached.

### `round_ledger`

Each row contains `round_id`, optional `round_number`, side, source-time span, observed outcome, `coverage_status`, evidence refs and notes. Edited or discontinuous footage must not receive fabricated round continuity.

### `candidate_events` and `review_set`

Each candidate records trigger type, time, optional round ref, trigger evidence, disposition and reason. The review set must partition every candidate exactly once into selected, excluded or deferred arrays. Selected candidates require an assessed evidence window. Exclusion is allowed, but must remain visible and justified.

### `evidence_windows`

Each window records `window_id`, `vod_id`, candidate and round refs, time, purpose, coverage status, sampling mode/fps, evidence refs, and notes. Each evidence entry repeats `vod_id` and `round_ref`. Use coarse windows for coverage, 4-8 fps dense windows for ordinary event reasoning, and native frames for firing/mechanics timing. A window labelled `ASSESSED` must cite evidence. Event, window and evidence spans must overlap and agree on source and round.

## Event-card contract

Every event card requires:

- one selected `candidate_ref` and one or more assessed `window_refs`;
- source start/key/end milliseconds and round when known;
- one analysis lane;
- `OBSERVED`, `INFERRED`, or `UNVERIFIED` claim status and categorical confidence;
- direct observation, interpretation, alternative explanation and counterfactual/next action;
- separate decision, execution and outcome ratings;
- mechanics basis (`NATIVE_FRAMES`, `INPUT_TELEMETRY`, `COARSE_ONLY`, `NOT_APPLICABLE`);
- one or more evidence refs.

Daily reports contain 6-12 event cards. This is large enough to expose counterexamples and small enough to remain an everyday workflow. Deep-dive may contain any non-negative number; a metadata/hold report can therefore remain honest rather than inventing events.

## Pattern contract and opportunity denominator

Every pattern includes:

- `opportunity_definition`: what counted as an eligible assessed opportunity;
- `opportunity_refs`: all eligible event ids;
- `support_refs`: at least two event ids showing the pattern;
- `counterexample_refs`: event ids where the same opportunity did not show the pattern;
- `counterexample_search`: how the frozen opportunity set was searched. If the list is empty, begin with `NONE_FOUND_IN_FROZEN_UNIVERSE:` and explain the searched universe;
- evidence refs, summary, importance, status, confidence, alternative explanation and next action.

This denominator prevents selected-error frequency from masquerading as true recurrence. The validator requires support and counterexample sets to be disjoint subsets of the opportunity set. A report may contain fewer than three patterns when evidence is insufficient; it must never pad to three.

Support events must come from at least two distinct known rounds. Multiple clips from one round may clarify one case, but cannot establish a repeated pattern.

## Daily report

Required, sustainable structure:

1. conclusion first;
2. coverage and evidence boundary snapshot;
3. up to three repeated patterns, including opportunity/support/counterexample counts;
4. exactly two training tasks;
5. 6-12 evidence-linked event cards;
6. compact seven-dimension table;
7. supported information-call-behavior chains;
8. evidence-bound strengths and unresolved questions;
9. cited evidence index only.

Daily omits full round narrative, exhaustive score chain, expanded seven-dimension
essays, export assets and complete artifact manifest. It may say that these were not
assessed.

## Deep-dive report

Expanded structure:

1. conclusion, priority patterns and prescriptions;
2. source specification and method;
3. coverage summary, round ledger, candidate/review-set audit and cut/missing-round boundaries;
4. observed score progression;
5. complete event cards and dense/native sampling basis;
6. seven dimensions in detail;
7. information-call-behavior chains;
8. collaboration and trade network;
9. decision-execution-outcome matrix;
10. strengths and priority weaknesses;
11. training plan;
12. unresolved questions and material/experiment validity;
13. complete evidence index and reproducibility manifest.

Publication exports may build on deep-dive, but the analysis is complete without a predetermined page count, QR code, eleven boards, or duplicated source video.

## Paired and team report adapters

The existing `review.json` remains authoritative for a first-person personal
review. Do not overwrite its information-bound judgments with replay hindsight.
For paired analysis, add an alignment manifest that stores independent live and
replay source ids/windows, round and event anchors, confidence, conflicts, and the
replay effect (`CONFIRMS`, `REFINES`, `CONTRADICTS`, or `NO_CHANGE`).

A team tactical review is a separate player report linked to the same source
manifests, alignment manifest, and internal analysis notebook. The internal record
retains map/version confidence, side and composition, assessed rounds, team-level
opportunity sets, supporting rounds, and counterexamples. Select the few protocols
the evidence supports; three is a reading-budget suggestion. Every substantive
claim remains mapped to `OBSERVED`, `INFERRED`, or `UNVERIFIED`, a source-local
millisecond window, and evidence IDs in the internal record and share-safe appendix.
Follow
[team-tactical-review.md](team-tactical-review.md) and
[map-context.md](map-context.md).

Communication attribution is an optional linked evidence layer. Anonymous
transcripts may be included, but a named speaker requires the segment-level fields
and confirmation state in [speaker-confirmation.md](speaker-confirmation.md).

## Deterministic rendering

For identical semantic JSON, the renderer:

- validates all hard gates before writing;
- validates the checked-in JSON Schema with a standard-library implementation, so missing `jsonschema` cannot turn an invalid enum, required field, profile cardinality, or unexpected property into a pass;
- sorts patterns/tasks by rank and stable id;
- sorts rounds, candidates, windows, events, score points and evidence by source time then id;
- derives all visible timecodes from integer source milliseconds;
- normalizes Markdown to UTF-8 with `\n` line endings;
- leaves epistemic and coverage labels unchanged;
- resolves template placeholders and fails if any remain;
- returns a SHA-256 for the rendered Markdown.

`--profile` is an assertion, not an override: when supplied, it must equal `review.report_profile`. `--output` is accepted only below an explicit or inferred `<project-root>/work/vod-runs/` and must not equal `source.source_path`; violations return `HOLD_OUTPUT_PATH`. Programmatic callers should use `write_markdown_report(...)` rather than reimplementing this gate.

Model wording is not expected to be deterministic. The rendering and validation of a fixed `review.json` are.
