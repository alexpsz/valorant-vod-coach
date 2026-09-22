# Coaching-first VOD workflow

## Purpose

The workflow turns a local first-person recording, optionally paired with a global
replay, into explanations of decisions, tactics and trainable actions. Source-local
evidence supports those explanations. Human/model review remains responsible for
meaning; deterministic scripts guard source identity, coverage, evidence references
and structure. `coaching-first.v2` changes the analysis and editorial contract,
not the media runtime or the legacy single-source JSON schema.

## Release levels

1. `DESIGN_READY`: the Skill, contracts, metadata probe, validators, and tests exist.
2. `MEDIA_RUNTIME_READY`: an approved local FFmpeg/FFprobe toolchain has passed
   synthetic PTS, frame-count, window-boundary, CFR/VFR, and A/V sync tests.
3. `CALIBRATED`: the calibration VOD meets the acceptance protocol.
4. `REGRESSION_GREEN`: the frozen pipeline repeats deterministically on the
   regression VOD without incompatible cache reuse.
5. `BLIND_ACCEPTED`: the frozen pipeline and independent human gold set pass on an
   unseen VOD. Tuning on that VOD invalidates its blind role.

Never abbreviate these states to a generic "passed".

## Run state machine

```text
NEW
  -> PROBED
  -> HOLD_MEDIA_RUNTIME | SOURCE_READY
  -> INDEXED
  -> COVERAGE_CONFIRMED
  -> EVIDENCE_READY
  -> REVIEW_DRAFTED
  -> REPORT_DATA_CHECKED
  -> REPORT_READY
```

- A missing extraction runtime stops at `HOLD_MEDIA_RUNTIME`.
- Invalid PTS, window boundaries, or A/V alignment stop at `FAILED_EVIDENCE`.
- A report-contract or evidence-policy violation stops at
  `FAILED_REVIEW_VALIDATION`.
- Only checked report data may be rendered as a finished local report. Earlier output is
  named `review.draft.json`.

This is the existing single-source script state machine. It does not automatically
execute the notebook, paired narrative or content review described below. New
complete paired exports need those Agent stages and the share-package gates even
when a script returns `REPORT_READY`.

## Stages

### Prepared input: stage A ends before analysis

Manual harness execution is the primary product route. The host-neutral
`python -m valorant_analysis` CLI records a separate run bound to the frozen
preparation and common analysis rules. It supplies evidence/phase checks, not
automatic perception. Use the checked-in 4/8 FPS dense extractor for ordinary
causal windows. See project `docs/harness-guide.md` for commands; keep actual
viewing, interpretation and final content review as explicit Agent work.

The optional API case route is an explicitly narrowed experiment using the same
media and evidence contract. Its model output/structural state does not advance
the full-review release levels or authorize publication.

When a player submits a frozen `analysis-handoff.json`, first follow
[prepared-handoff.md](prepared-handoff.md) and run the canonical read-only handoff
validator. Reuse the exact map/roster/side declarations, audio artifacts and
one-sample human confirmation scope. Read actual coverage and gaps; a valid
WITH_GAPS preparation may still be usable. No full video index, round ledger,
dual-source alignment or complete review is a prerequisite for preparation.
The user manually starts Agent B; B performs the stages below. Source clocks,
gameplay interpretation, live/replay information discipline and report acceptance
remain B's responsibility. Do not restart baseline forms or per-sentence approvals.

### 0. Establish scope and capabilities

Choose `daily-review` or `deep-dive`. Record the requested scope and user markers.
Initialize `run-manifest.json` before probing so the profile, source stat identity,
and configuration hash are fixed. Run the capability gate and read-only metadata
probe before any extraction. Record
every stream; never rely on default-track flags. Keep unconfirmed audio semantics
as `unknown` or `single_mixed`.

### 1. Build global navigation coverage

Use the selected profile to build a roughly one-second source-time index. Each
sample records requested time, actual PTS, configuration identity, path, and hash.
The index is for navigation and candidate discovery only. Low-motion intervals may
not be silently skipped.

Generating both source indexes first is allowed. Inspect live information and
record its judgments before inspecting hidden replay nodes; independent coverage
does not mean both perspectives must be viewed before the live assessment.

### 2. Build the round ledger

Partition the actual match interval into confirmed rounds, provisional rounds,
menu/loading/post-match ranges, or explicit `UNASSIGNED` ranges. A round number may
be unknown, but every interval needs an id and boundary status. Do not infer missing
round outcomes from the final score.

When a first-person VOD and replay cover the same match, build each round ledger
independently and then follow [paired-vod-alignment.md](paired-vod-alignment.md).
Replay acceleration or skipped waiting time forbids a single fixed time offset.

### 3. Preserve the complete candidate population

Create `event-candidates.jsonl` before selecting report events. Include every
identified player death, every user marker, detectable round boundaries and
post-plant phases, and the profile's control windows. Discovery methods such as
audio peaks, scene changes, OCR, or HUD changes create candidates, not conclusions.

Create `review-set.json` with selected, excluded, and control candidates plus
reasons and coverage metrics. This is the bridge between traceable clips and a
representative review.

### 4. Establish context and extract causal evidence

Start `analysis-notebook.md` following [coaching-analysis.md](coaching-analysis.md).
Record stable player/agent identities and resources relevant to selected decisions,
map structure and the actual dynamic state. Freeze live-information judgments before
consulting hidden replay information. If already exposed to replay, record that
provenance. For paired work, inspect the replay index independently, align by round
and event anchors, then add actual team/opponent state and the replay effect.

Do not require all ten players' every resource to be readable. Retain unknowns and
resolve only those that affect a proposed assessment. Link shared facts to the
existing evidence records so both reports and their captions use the same basis.

Use standard windows around selected candidates, clamped to known round boundaries.
Merge substantially overlapping windows. Preserve continuous audio for each mapped
track only after the audio-window path has passed timing calibration. The current
legacy v1 extractor implements native visual frames and returns
`HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED` for audio requests; it must not emit a
placeholder clip or communication evidence. A validated preparation can instead
supply the separate local speech path's artifacts, subject to their actual timing,
coverage, model and evidence acceptance. Record actual PTS, extraction
arguments, tool identity, and asset hashes. Extend to a full round when the causal
decision predates the standard window or its outcome continues afterward. Classify
material gaps as not reviewed, truncated window, unavailable source, unavailable
tool or ambiguous after inspection. Available decisive continuation must be checked
before the dependent case is finalized; an `UNVERIFIED` label alone does not close
an incomplete analysis window.

### 5. Upgrade only claims that need native frames

Use actual source PTS at the source frame rate for first-shot timing, visible motion
versus firing, burst-to-spray transition, post-kill reset, multi-target switching,
or any disputed sequence below about 250 ms. Never interpolate frames. If the
upgrade cannot be produced, keep the conclusion `UNVERIFIED` or omit it.

### 6. Interpret cases and synthesize the match

Write `review.draft.json` using the report schema. Every substantive event separates
observation, interpretation, decision quality, execution quality, outcome,
alternatives, counterfactual, and training action. Repeated patterns require a
defined opportunity population, support across distinct rounds, and retained
counterexamples. Run validation before rendering the legacy internal evidence view.
That deterministic view is not the required prose style for the player report.

In the notebook, connect setup, information, utility, state changes, decisions and
outcomes. Check alternatives against map state, resources, agent mechanics and live
information. Then explain meaningful phase/score changes across rounds, considering
economy and observed opponent responses with competing explanations. Do not let
every symptom become a generic trade-line diagnosis.

For a team request, keep the checked individual report intact and render a separate
team tactical report from the same accepted evidence and alignment manifest. Apply
[team-tactical-review.md](team-tactical-review.md) and
[map-context.md](map-context.md); do not re-decode the whole match when the existing
evidence already covers the required team windows.

### 7. Author, edit and review the player reports

Use the paired templates as editorial starting points, not mandatory chapter order.
Keep case timecodes and material uncertainty visible. Retain statuses, claim IDs,
dual windows, opportunity sets and detailed method in the notebook and a share-safe
appendix/collapsed evidence view. Every claim still resolves to its evidence.
The personal and team reports answer different teaching questions from shared facts.
Use round indexes for navigation, cases for causes, synthesis for match meaning and
training for conditional actions; remove repeated explanations and empty sections.

Perform the three content reviews in `coaching-analysis.md` against the actual
report/caption/HTML revision. Only then run format/visual/interaction/privacy and
archive QA. A failed content review cannot be replaced by a structure-check PASS.

## Cache identity

Record source identity, extraction config/tools, analysis profile/rules/model and
export rules separately. Reuse media evidence only if its source, extraction config
and generating tools still match. Recheck affected interpretations when analysis
rules or model/prompt change, and rebuild affected exports/QA when wording or layout
changes. Unknown dependencies prevent reuse. A changed input invalidates dependent
artifacts, not unrelated source data; a filename or past exit code is insufficient.
Historical `LOCAL_READY` is evidence of the recorded revision's prior delivery, not
new content acceptance. Do not silently relabel its two-second coverage as 1 Hz.

## Share-package export by mode

For ordinary `daily-review` and standalone `deep-dive`, a share package remains an
optional export layer over a checked review. For paired first-person plus replay
input using machine field `publication_profile: paired-complete-share`, the complete
artifact set in [share-package-contract.md](share-package-contract.md) is the default
required deliverable unless the user explicitly narrows it. In either case, export
must not re-analyze the match or add new facts. Source video remains external and is
never included in the share package.
