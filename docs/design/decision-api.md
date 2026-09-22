# Shared decision API bridge

`valorant_analysis.decision_api` lets a configured image/JSON adapter propose one
typed decision action inside an existing shared run. The primary entry remains a
user-started assistant with a copied prompt: see [the Harness guide](../harness-guide.md).
The API uses the same registered evidence, decision contracts and runtime. It does
not start another run, alter a frozen handoff, or substitute provider-specific
rules for the repository's coaching and content-review contracts.

This bridge and the older `case_api` experiment have different scopes.
`decision-api-prepare` / `decision-api-execute` continue an existing run with one
`case`, `request` or `stop` action. `api-prepare` / `api-run` create a separate,
explicitly selected POV case experiment with draft and review calls. Neither
API command pair establishes complete paired-review delivery.

## Stable interface and responsibility

```python
prepare_step(run_path, request, project_root=None)
execute_step(run_path, step_id, *, plan_sha256,
             approve_transfer=False, allow_cloud=False,
             project_root=None, transport=None)
```

`run_path` is the existing `analysis-run.json` returned by the shared `start`
command. The request selects existing cases and registered frame IDs; it does not
accept a source filename, media command, arbitrary attachment path or tool list.

```json
{
  "profile_id": "local-vision",
  "case_ids": [],
  "image_refs": [{"packet_id": "own-pov-window", "evidence_id": "own-frame-id"}],
  "instruction": "Inspect the selected context and return one evidence-bound case, evidence request, or scoped stop.",
  "max_output_tokens": 4096
}
```

The IDs above are placeholders. Use IDs from your own run; this is an interface
example, not match evidence or a report-quality example. At least one case or
image is required. Cases and packet/image pairs must be distinct. A case-only
step can reason over supplied records, but it has no new image observation basis.

The deterministic layer checks source identity, timestamps, reference resolution,
sampling restrictions, information scope, revision lineage and allowed state
changes. The model interprets the supplied evidence, proposes feasible alternatives,
or states a concrete missing-evidence question. Actual media inspection and the
final report's factual, tactical and teaching review remain explicit work. Report
prose and its claim mapping use the same accepted records across both routes.

## Local preparation and exact transfer consent

`prepare_step` does local work only. It validates the run and profile, reads the
explicitly selected derived images, and writes a new folder beneath the ignored
run directory: `decision-api/<step_id>/`.

| Artifact | What the operator reviews |
| --- | --- |
| `plan.json` | Profile, endpoint, model, deployment, selected cases/images, source and code identities, budgets, transfer categories and planned HTTP calls |
| `payload.json` | Full normalized messages, output schema and output-token limit |
| `wire-payload.json` | Provider-specific inference JSON, including selected image bytes as base64 |
| `step.json` | Consent state, plan-file digest, artifact paths and later attempt state |

Preparation returns these paths and `plan_sha256`. Review all three transfer
artifacts before executing. The returned **`plan_sha256` is the SHA256 of the
actual `plan.json` file**, including its formatting; use the returned lowercase
digest or independently calculate the same file hash. The plan separately binds
saved payload-file hashes and the actual serialized HTTP-body hashes in
`wire_calls`. Authentication headers are populated from the environment at
execution and are not saved in these artifacts.

The allowlist includes selected structured case fields and their current revision
receipts (`revision`, `sha256`), stable participant IDs,
allowed source IDs/roles/durations, current scope, phase and exposure declarations,
the instruction, selected frames and their provenance. Automatic collection of
source video, audio, transcripts, handoff prose, private files and source paths is
absent. Local image paths appear in the local plan for inspection; adapter
messages use image bytes and provenance rather than those paths.

Selected free text is transmitted verbatim. Field selection is not a secret,
path or privacy sanitizer: an instruction or existing case statement can contain
personal text if the caller put it there. Inspect the complete payload; do not
include private reports, report-quality samples, recordings, audio, annotations
or their derived prose in public examples. Your own frames may visibly contain
names and chat, so exact approval covers those visible contents too.

`execute_step` requires `approve_transfer=True` plus that exact digest. Cloud
deployment also requires `allow_cloud=True`; both defaults are false. Protocol
verification and a valid handoff are separate from transfer consent. They do not
authorize a send. Any change to the bound run, handoff/source identity, selected
case or image, profile, adapter/code, plan or payload requires inspection and an
appropriate new preparation; do not edit recorded hashes to retain an approval.
The same checks run immediately before each planned HTTP call and before applying
the response, including the second call after an Ollama metadata check. Hashes
detect changes; they are not a filesystem sandbox against hostile local writers.

## One generation and bounded engineering resources

Each step calls `providers.generate` once, using the profiles and synthetic
protocol records shared with `case_api`. The adapter names are
`openai_responses`, `openai_chat`, `gemini`, `anthropic` and `ollama`.
Each serializes the same action schema into its implemented structured-output
form. Compatibility claims do not guarantee that an endpoint accepts that schema
or those image fields; unsupported behavior remains a HOLD.

For a local Ollama profile, generation performs an additional POST to `/api/show`
before the inference POST to `/api/chat`. Its metadata must support local model
execution rather than a remote model. Therefore an approved local Ollama step has
at most **two HTTP calls and one generation**, while other supported deployment
paths have at most **one HTTP call and one generation**. The extra metadata call
is explicit in `wire_calls`, `max_wire_calls` and the attempt record. A loopback
URL by itself does not prove local inference. The synthetic protocol probe is a
separate explicitly invoked operation, outside this step's inference count.

| Resource | Bridge limit |
| --- | --- |
| Selected images per step | 24 |
| Combined selected image bytes | 6,000,000 bytes |
| Existing selected cases per step | 8 |
| Output tokens per step | 1–8192; default 4096 |
| Serialized inference request | 16 MiB |
| Provider response | 4 MiB |
| Prepared steps per shared run | 16 |
| Generation calls per step | 1; no automatic model-review or repair call |

These are engineering budgets, not quality, sufficient-coverage or acceptance
thresholds. Prepared but unused steps also occupy the step budget. The bridge
does not silently drop images, shorten a causal window, lower output limits or
retry until a schema passes. Use explicitly selected pages and preserve coverage
in shared evidence records. One page cannot establish that a whole packet,
causal phase or match has been viewed.

## Applying an action and retaining failures

The output object contains `action`, `case`, `request` and `stop`; exactly the
named action is non-null. Provider JSON/schema validation runs first, followed
by the bridge's selected-context check and one shared operation:

| Action | Shared operation | Effect |
| --- | --- | --- |
| `case` | `decision_runtime.submit_case` | Validate and register a typed case revision |
| `request` | `decision_runtime.request_evidence` | Record a scoped evidence question; media execution remains separate |
| `stop` | `decision_runtime.stop_case` | Record a stop reason and unresolved dependencies for a selected case |

New or changed observation/identity rows may cite only images selected for this
approved transfer. Exact prior records may be carried forward from explicitly
selected cases; this is context reuse, not a new viewing claim. An image on disk,
an unselected packet or a returned path is not evidence that the API model saw it.
Requests, stops and revisions of existing cases must target a selected `case_id`.
For `DECLARED_PREDECISION_CONTEXT`, the entire transmitted image page and selected
prior-case context must respect the source and decision cutoff; merely citing an
earlier frame does not remove exposure to later images. Prior replay exposure or
unknown/later context requires an appropriate reconstruction/audit declaration.
Free text and the model's earlier knowledge are outside that mechanical check;
the exposure field remains an honest declaration, not a proof of blindness.
Source-local time, event identity, POV/replay phase and native-sampling requirements
remain governed by the shared contract.

There are no model tools to execute FFmpeg, shell commands, network actions,
`freeze-pov` or `open-replay`. A request may verify one observation or close
context; only `DISTINGUISH_EXPLANATIONS` requires competing explanations. The
operator inspects it and invokes the checked-in media/evidence commands when
appropriate. A request or stop is not a completed report.

Preparation and execution share one `.writer.lock` across all API steps in the
run. Consent and validation failures before an attempt send zero requests. Once
an attempt is durably recorded, that step cannot be sent again, including when
no inference is confirmed. A known provider rejection or invalid action remains
recorded and requires separate preparation/approval for any new attempt.

`IN_FLIGHT`, `HOLD_REQUEST_OUTCOME_UNKNOWN` and an interrupted execution lock
require inspection, not resubmission. An unresolved in-flight/unknown step blocks
both new preparation and execution in that run; another step cannot bypass it.
Incomplete preparation folders also block continuation. There is no automatic
reconciliation or resend command. Preserve the records and inspect the actual
provider receipt/usage and local outcome. A timeout does not establish that a
provider did no work or charged nothing. Do not remove a lock while its worker
may still be active or rewrite an unknown outcome as a failed request.

Invalid output stays local with its provider or action error. It must not leave
a partially accepted case, request or stop. `STEP_APPLIED` only reports that the
single shared action was registered: `coaching_acceptance` remains
`NOT_ASSESSED`, `global_completion` remains false, and publication authority is
unchanged.

## Capability, quality and follow-up evidence

The protocol probe checks synthetic multi-image ordering and JSON output for the
configured adapter/model. Its time-bounded receipt binds the profile and adapter
fingerprint. Neither provider name, subscription label, declarations, protocol
PASS nor fake-transport tests establish tactical qualification. Record requested
and observed model/configuration separately; absent observation remains
`CONFIG_UNVERIFIED`.

This bridge sends selected still images and text. It has no source-video upload,
continuous-video understanding, audio upload, ASR, diarization or speaker-reference
transfer path. An audio request is recorded with
`HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED`; images cannot establish audible content or
that no callout occurred. Separately prepared local audio artifacts remain subject
to their own timing, audibility, identity and coverage checks in the manual Harness.
Provider advertising for video/audio does not implement those paths here.

Assess quality at separate layers:

| Layer | Diagnostic question |
| --- | --- |
| Input sufficiency | Was decisive, readable evidence available within the allowed player-information boundary? |
| Evidence association | Did tools and records bind the correct source, event, clock, stream, identity and delivered page? |
| Model reasoning | Do premises, alternatives and conclusions follow from allowed evidence, with contrary evidence and unknowns retained? |
| Report expression | Does final prose preserve the accepted judgment, uncertainty and a usable teaching action? |

Use the [decision evaluation contract](decision-evaluation.md) for controlled
conditions, independent scoring, missingness and comparability. Deterministic
validation checks an accounting contract; it is not a coach-quality score.

Training follow-up belongs to that evaluation workflow. Link each report action
to a stable `training_action_id`, its reviewed case/judgment and applicability
conditions; record the drill, observable action metric, dose and stop/upgrade
rule. In subsequent recordings, identify eligible opportunities under a declared
rule, retain their evidence and assessments, and record success, misapplication
and unknown assessment. Kills or match wins are not opportunity denominators. See
[Subsequent training opportunities](decision-evaluation.md#subsequent-training-opportunities)
for current tracker input and import commands.

The shared import interface is
`evaluation.import_training(frozen_path, data_path, output, root=None)`;
`evaluation.evaluate(..., training_paths=())` consumes the imported tracker.
It binds the `decision-evaluation.v1` evaluation suite, not a new API run. The
bridge does not automatically extract report actions, create that suite or upload
follow-up records. Operators supply and review the action/evidence links.

Input `records` retain match/player/action/period identity, provenance, reviewer,
eligibility/applicability, evidence reference and opportunity aggregates. For
auditable opportunity detail, include `opportunities` plus record-level
`observable_metrics` and `stop_condition` text. Each opportunity carries
`opportunity_id`, `source_id`, `window_ms`, `evidence_reference`, an
`observed_metrics` object, and boolean-or-`UNKNOWN` values for `eligible`, `success`
and `misapplication`. Ineligible or unknown eligibility requires unknown outcome
values. Supplied aggregate counts must match the detail; duplicates across
periods/imports are rejected and unknown assessment stays visible in missingness
bounds. Aggregate-only records remain supported with
`UNKNOWN_AGGREGATE_ONLY` missingness, not assumed complete observation.

Keep before/after/control periods, applicability, real/synthetic provenance and
reviewer types separate. No future material means `NOT_ASSESSED`. Even observed
later success is only `DESCRIPTIVE_ONLY`; `causal_training_effect` remains
`NOT_ASSESSED` and does not establish that advice caused improvement.
Public delivery consists of tools, contracts, prompts and checks; users supply
their own media and annotations. Comparing the same versioned process does not
require publishing internal reports or private quality samples.
