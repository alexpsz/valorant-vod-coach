# Evidence policy

## Purpose and scope

Apply this policy to every coaching claim produced from a VALORANT recording. The first acceptance set consists of complete first-person OBS recordings with one stereo mixed audio stream. A first-person recording preserves what the player could see and what OBS captured; it is not global replay, input telemetry, server telemetry, or a reliable speaker-separation source.

The report must preserve unknowns. Explain the best supported decisions and lessons
without inventing facts from score, sparse frames or hindsight. For
`coaching-first.v2`, status labels, IDs, confidence and full time windows belong in
the internal record and share-safe evidence appendix; player prose uses timecoded
cases and linked claim mappings. Material uncertainty stays beside the judgment.
See [coaching-analysis.md](coaching-analysis.md) for shared facts, causal gap closure
and content review. Hiding administrative labels must not hide uncertainty.

## Keep evidence status separate from coverage status

Use exactly these epistemic statuses for claims:

- `OBSERVED`: directly visible, audible on a confirmed track, present in metadata, or explicitly confirmed by the user. Cite evidence ids and a source-time window.
- `INFERRED`: a coaching interpretation derived from observations. Cite evidence, state confidence, state at least one plausible alternative explanation, and give a counterfactual or next action.
- `UNVERIFIED`: the required evidence is absent, ambiguous, or unsupported by current tools. Do not rewrite it as a low-confidence fact.

Use exactly these coverage statuses for what was or was not reviewed:

- `ASSESSED`
- `PARTIALLY_ASSESSED`
- `NOT_ASSESSED`

`NOT_ASSESSED` is not a claim status and does not mean that an event did not happen. It means the workflow did not evaluate that opportunity, round, window, or rubric dimension.

## Source time and stable references

- Store time as zero-based integer milliseconds from the original source: `source_ms`.
- Every time span must satisfy `0 <= start_ms <= key_ms <= end_ms <= source.duration_ms`.
- Convert source milliseconds to `HH:MM:SS.mmm` only in the deterministic renderer.
- Keep `round_id`, `candidate_id`, `window_id`, `event_id`, `evidence_id`, and `pattern_id` unique and stable within one review.
- Every reference must resolve. A nearby timestamp is not evidence of causation by itself.
- The source record retains an immutable absolute `source_path`; every event, evidence window and evidence entry repeats the matching `vod_id`, and every round-scoped evidence entry repeats `round_ref`.
- Derived frames, clips, audio and transcripts must retain source id, stream index, source-time span, extraction configuration and integrity state.
- Event, evidence-window and cited-evidence time spans must overlap. Their `vod_id` and `round_ref` values must agree with the selected candidate and round ledger.

## First-person boundary

First-person footage alone cannot establish:

1. exact off-screen enemy or teammate locations, sight lines, cooldowns, or intentions;
2. a globally unique optimal decision;
3. why an off-screen teammate did not trade, rotate, use utility, or communicate;
4. that later replay/X-ray knowledge was available to the player at decision time;
5. keyboard state, server-side velocity, hit registration, packet loss, or network causation;
6. that a good result proves a good decision, or a bad result proves a bad decision.

Describe visible geometry and timing. Phrase recommendations as safer or higher-value candidates under the information visible at the time. Rate decision quality, execution quality and outcome separately.

## Single mixed-audio boundary

Use [speaker-confirmation.md](speaker-confirmation.md) when transcription,
diarization, target-speaker extraction, or named attribution is requested.

For a single mixed stream:

- Set `source.audio.mode` to `SINGLE_MIXED` and global `speaker_attribution` to `UNKNOWN`.
- Record the shortest tactically relevant audible content and its time. Do not infer a named speaker from voice quality.
- A specific speaker label requires a traceable original-window human confirmation
  or `INFERRED_FROM_USER_ANCHOR` under a validated policy; `SEPARATE_TRACK` is
  impossible on a single mixed source. Automatic target identity stays inferred.
  See [prepared-handoff.md](prepared-handoff.md) for the shared validator's positive
  anchor, scope, source-window, policy and model/config gates.
- “Not audible in the mix” does not prove “nobody called it”. Game audio, routing, gain, clipping or editing may hide a call.
- Evaluate communication as three separate stages: information became available, a call became audible, and a first-person behavior became visible. A missing stage is `UNVERIFIED`; the causal assessment remains `INFERRED` at most.
- Do not expose unrelated names, accounts, or private conversation. Retain only the minimum tactically necessary transcript.

## Sparse coverage is not mechanics evidence

A coarse one-second index provides coverage and candidate discovery. It cannot establish stop timing, first-shot timing, burst reset, target switching, or hit-order mechanics.

- Mechanics claims about firing discipline require native-frame evidence around the key point or input telemetry.
- Crosshair pixel motion alone cannot prove moving while shooting; view rotation, recoil and animation are confounds.
- If the required native window was not assessed, mark the mechanics claim `UNVERIFIED` and its coverage `NOT_ASSESSED` or `PARTIALLY_ASSESSED` as appropriate.
- Video without network/input telemetry cannot diagnose packet loss, server registration, input delay, or exact player velocity.

## Preserve the selection denominator

The two successful reference analyses used complete sparse coverage followed by dense critical windows. Preserve that method as auditable ledgers, not only as prose:

1. `round_ledger` records discovered rounds and whether each was assessed.
2. `candidate_events` records every mechanically or manually nominated candidate and its selection disposition.
3. `review_set` freezes the selected, excluded and deferred candidate ids and states the selection policy.
4. `evidence_windows` records what was actually decoded and at what sampling level.
5. `coverage_summary` cross-checks the ledgers and states `ASSESSED`, `PARTIALLY_ASSESSED`, or `NOT_ASSESSED`.

This prevents a report from quietly selecting only mistakes and then calling their frequency a player habit.

## Event, opportunity, pattern, counterexample

- One event is a case, not a habit or repeated weakness.
- A pattern must define its opportunity denominator in `opportunity_definition` and list all assessed eligible event ids in `opportunity_refs`.
- `support_refs` must contain at least two distinct eligible events from at least two distinct known rounds.
- `counterexample_refs` contains eligible events where the player did not show the candidate problem. It may be empty only when the assessed denominator genuinely contains no counterexample.
- When that list is empty, `counterexample_search` must begin with `NONE_FOUND_IN_FROZEN_UNIVERSE:` and name the frozen opportunity universe that was searched.
- Support and counterexample refs must be disjoint subsets of opportunity refs. Any neutral opportunity remains in opportunity refs and is explained in the pattern summary.
- Patterns are limited to three. Rank `P1/P2/P3` by recurrence, round impact, evidence strength and trainability; do not manufacture decimal scores.
- A strength also requires direct evidence or a clearly labelled inference. K/D and final score are not sufficient process evidence.

## Training prescriptions

Each training task must cite an existing pattern or reviewed event and contain an
objective, procedure, observable success metric, dosage, and stop/upgrade rule.
The legacy single-source `daily-review` JSON adapter requires exactly two tasks;
new player reports select a small evidence-supported set without a quota. If fewer
than three repeated patterns clear the gate, training may target a supported
strength or a clearly labelled event-level candidate; never invent a pattern.

## Hard report failures

The following source, reference and interpretation failures apply to all reports.
Profile cardinalities and `--profile` assertions below remain compatibility checks
of the legacy `review.json` / `render_report.py` adapter; they are not quotas for
`coaching-first.v2` player-facing prose. Reject the affected output when:

- duplicate, dangling or wrong-type ids;
- a source-time span is reversed or outside the source duration;
- event, window and evidence source/round ids disagree, or their time spans do not overlap;
- coverage counts do not match their ledgers, or review-set candidate partitions overlap or omit candidates;
- a selected candidate has no assessed evidence window, or an event cites an unselected candidate;
- a substantive event lacks observation, evidence refs, status, confidence, alternative explanation, or next action;
- a pattern lacks its opportunity definition, denominator, support refs or counterexample list;
- one event is called a pattern, support/counterexample refs are outside the opportunity denominator, or the two sets overlap;
- more than three patterns or, for daily reports, not exactly two training tasks;
- a pattern's support events do not span at least two known rounds;
- a daily report has fewer than 6 or more than 12 event cards;
- a single mixed stream is treated as separated audio, or a named speaker lacks
  a resolving original human confirmation or validated inferred assignment;
- an `OBSERVED` communication stage lacks direct evidence and source time;
- firing-discipline mechanics are asserted from coarse-only sampling;
- first-person footage is labelled or narrated as global knowledge.
- replay-only knowledge is attributed to a live player, or independent VOD clocks
  are presented as one fixed-offset timeline despite replay speed/seek changes;
- a team recommendation uses a named map feature that was neither visible in the
  VOD nor verified for the recording's map/version.
- a requested render profile differs from `review.report_profile`;
- a requested output is outside `<project-root>/work/vod-runs/` or equals the immutable source path.

Unknown score, missing rounds and unavailable evidence need not block unaffected
useful analysis. They lower coverage and limit dependent claims. Distinguish actual
source/tool limits from available but unreviewed or truncated windows. If resolving
a gap could change the recommendation, inspect the relevant available continuation
before completing that case. Otherwise narrow/withhold the judgment and disclose
the scope; do not declare a complete assessment solely by adding `UNVERIFIED`.
Cross-report factual contradictions and unsupported assertions remain failures
even when labelled `INFERRED` or placed in an appendix.
