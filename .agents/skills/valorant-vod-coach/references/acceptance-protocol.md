# Acceptance protocol

Use this protocol whenever changing extraction, sampling, analysis prompts,
evidence rules, report structure, thresholds, or deterministic rendering.

This protocol governs the frozen acceptance corpus, not a requirement to replay
all VODs for every document edit. For workflow-only changes, record the design
revision and any calibration-content access, run relevant structural tests and
bounded independent rule evaluation, and leave unexecuted gameplay gates unchanged.
Before a new content-level acceptance run, freeze the new candidate and follow the
corpus gates below. Historical local delivery and synthetic tests are separate
from acceptance of the current coaching contract.

## 1. Truthful release state

The initial batch is `DESIGN_READY` only. Keep the four evidence layers separate:

| Layer | Initial state | Meaning |
|---|---:|---|
| Metadata | `PASS` | Cached read-only container and stream metadata is coherent and source stat is pinned. |
| Independent audio tracks | `LIMITATION` | One mixed stereo track cannot establish speaker or team identity. |
| Full decode | `UNVERIFIED` | Every packet/frame has not been decoded end to end. |
| Gameplay | `NOT_RUN` | No coaching judgment has passed acceptance. |

Never summarize these states as “the three VODs passed.” `metadata=PASS` is not
media-runtime, report-quality, coaching-validity, or end-to-end acceptance.

Release state advances through exactly five levels:

`DESIGN_READY -> MEDIA_RUNTIME_READY -> CALIBRATED -> REGRESSION_GREEN -> BLIND_ACCEPTED`

`release_status` is only a projection of `gate_evidence`, never authority by
itself. Every level up to the claimed level must be contiguous `PASS`, contain
the named mandatory checks, and point to existing project-relative evidence
artifacts. A later gate cannot be marked `PASS` ahead of the release string.
`acceptance-matrix.json` must independently agree with the manifest and, when
`--check-sources` is used, the current source-stat result.

## 2. Frozen corpus roles

- **CALIBRATION — `fixture-calibration.mkv`**: the only batch fixture that may
  guide prompt, rule, threshold, sampling, taxonomy, or report-format tuning.
- **REGRESSION — `fixture-regression.mkv`**: runs the calibration-produced
  candidate configuration unchanged. A defect may trigger a new design revision,
  but the revision must return through calibration before regression is rerun.
- **BLIND — `fixture-blind.mkv`**: content remains sealed until the
  candidate configuration, validators, report contract, and pass thresholds are
  frozen. Run it once for the revision.

Metadata-only inspection—path, size, mtime, Segment UID, duration and technical
streams—does not break the blind seal. Content exposure includes frames, audio,
transcripts, gameplay labels, candidate/event inspection, errors tied to game
content, and report conclusions. If any blind content is used to tune prompts,
rules, sampling, thresholds, schemas, ranking, drills, or prose, set eligibility
to `DISQUALIFIED_FOR_BLIND`. A later successful rerun is development evidence,
not a blind result. Promote a new unseen VOD for the next blind test.

Record every access in `acceptance/local/use-ledger.jsonl`. Allowed
`access_level` and `purpose` values are enumerated by the validator; unknown
values fail closed. `METADATA_ONLY` requires `content_accessed=false`, and
`SOURCE_FIXTURE` cannot be used as a label for content access.

## 3. Freeze gates and minimum thresholds

### Gate C0 — design freeze

Before content-level calibration, freeze the corpus roles, source identity,
status vocabulary, evidence policy, prohibited assertions, report profiles,
machine schemas, sampling configuration, and acceptance thresholds. Any change
creates a new `freeze_id`; do not silently reuse prior results.

### Gate C1 — calibration freeze

Calibration may pass only when all of the following hold:

1. source size/mtime and technical stream enumeration match the fixture;
2. every derived locator/window stays inside source time;
3. every candidate belongs to an explicitly frozen coverage universe;
4. every reviewed, excluded, and unresolved candidate is accounted for;
5. every substantive judgment has timestamped evidence and an alternative;
6. pattern opportunity denominators and counterexamples follow section 4;
7. prohibited assertions are zero; single-track communication attribution is
   `UNVERIFIED` unless the user separately confirms it;
8. deterministic internal artifacts validate twice from the same fixed semantic
   inputs with stable ordering; Agent-authored prose is not required to reproduce
   identical wording across independent generations;
9. for `coaching-first.v2`, the exact report revision passes the factual,
   tactical and teaching review in [coaching-analysis.md](coaching-analysis.md).

Freeze the resulting configuration as a new candidate. Calibration is not blind
evidence; with prior design and media-runtime gates satisfied, it may advance
only to `CALIBRATED`.

### Gate R1 — regression freeze

Run the regression VOD with the frozen candidate unchanged. Pass requires:

- zero source-integrity, schema, missing-artifact, timestamp-bound, dangling
  evidence-reference, prohibited-assertion, or status-promotion violations;
- 100% substantive-judgment evidence coverage;
- 100% accounting of the frozen candidate universe;
- declared opportunity denominator and counterexample treatment for every
  pattern; repeated patterns have at least two distinct supporting events;
- deterministic mechanical output for repeated identical semantic inputs, plus a
  separate content review of the actual player-facing revision.

If regression evidence changes any configuration or threshold, mint a new
`freeze_id` and return to C1. Do not patch against the blind VOD.

### Gate B1 — blind eligibility

Before opening blind content, the use ledger must show no content exposure and
the candidate must be frozen. Copy the candidate `freeze_id` into the blind run.
If either condition is false, stop with `DISQUALIFIED_FOR_BLIND`.

The ledger cannot certify its own freeze. For content access, the authoritative
manifest must have `candidate_configuration_frozen=true`, a non-empty
`freeze_id`, and an eligible non-`SEALED` blind state. The ledger row must bind
to that exact manifest `freeze_id`; its own boolean is corroboration only. Under
the current `SEALED` and unfrozen manifest, every `content_accessed=true` row is
a failure and disqualifies the fixture. Metadata-only rows do not break the seal.

### Gate B2 — blind acceptance

Apply the R1 thresholds once, without tuning. A failure is a real blind failure
or HOLD; retain it. Never tune on the third VOD and then relabel its rerun blind.
Blind acceptance still does not justify an end-to-end PASS if full decode remains
`UNVERIFIED` or gameplay output has not actually run.

## 4. Coverage universe, opportunity denominator, and counterexamples

Do not evaluate only memorable kills or deaths. Each run must freeze a **coverage
universe** before selecting the final report cards. The machine record must name
the universe, its construction rule, all candidate IDs, all reviewed IDs, and
each excluded ID with a reason. Counts must reconcile:

`universe = reviewed + explicitly excluded + unresolved`.

The denominator is not “events mentioned in the final prose.” It is all events
that met the frozen opportunity definition. For every reported pattern require:

- `opportunity_definition`: observable rule established before judging results;
- `opportunity_refs`: every event in the opportunity denominator;
- `support_refs`: at least two distinct opportunities if called recurring;
- `counterexample_refs`: opportunities where the behavior did not occur or did
  not lead to the claimed effect;
- `counterexample_search`: if none are found, explicitly record
  `NONE_FOUND_IN_FROZEN_UNIVERSE` and the complete search basis.

Support and counterexample references must be disjoint subsets of the declared
denominator. An omitted counterexample section is a validation failure. One
event may be a coaching example, but must not be promoted to a recurring pattern.

## 5. Evidence and forbidden claims

All substantive events, strengths, patterns, rubric ratings, score claims and
executive conclusions must resolve to an evidence ID whose source time satisfies
`0 <= start_ms <= key_ms <= end_ms <= duration_ms`.

Reject factual assertions that first-person/mixed-track evidence cannot prove:

- an unseen enemy location or global team state;
- private teammate intent;
- exact keyboard/mouse input from rendered motion;
- network/server causality from the outcome alone;
- a globally optimal play without full-state evidence;
- speaker/team attribution from the single mixed audio track alone, without a
  traceable human anchor or independently validated inferred assignment;
- moving-while-shooting inferred only from crosshair pixel motion.

Equivalent wording remains forbidden even when an assertion tag was omitted;
machine validation is followed by a semantic evidence audit.

## 6. Validator boundary

`validate_run.py` validates this acceptance corpus: frozen roles, progression,
matrix consistency, blind-use authority, media cross-links, evidence coverage,
opportunity denominators and counterexamples. It is not the ordinary report
schema validator. When `--review` is supplied, a separate PASS receipt from the
report contract must be supplied with `--report-contract-result`; acceptance
checks then add only corpus-specific cross-links and gates.

## 7. Local corpus configuration

The authoritative fixture is `acceptance/local/manifest.json`. Run
`scripts/validate_run.py` for the static contract, matrix, use ledger and optional
stat/run/report cross-links. Tests may use synthetic JSON and source `stat`; they
must not scan, hash, decode, transcode, repair, upload, or rewrite the acceptance
MKVs.

Private corpus identifiers and filenames belong in ignored `config/acceptance.local.json` (`corpus_directory`, `roles`, `files`). Without a local corpus, corpus-dependent tests are SKIP; this is not gameplay acceptance. The fixture names above are illustrative, not distributed recordings.
