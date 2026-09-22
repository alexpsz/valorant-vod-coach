# Local decision-quality evaluation

`python -m valorant_analysis.evaluation --help` exposes `freeze`, `prepare`,
`import`, `evaluate`, and `training`. This standard-library tool creates local
JSON artifacts. It never starts Codex, Antigravity, Claude Code, generic/API
models, media decoding, or network requests. Generated files must be under the
project's ignored `work/vod-runs/` directory. Existing outputs are never replaced.
It does not discover or consume a private corpus: only explicitly supplied JSON
is read; declared source fingerprints and media paths are not opened or verified.

The public deliverable is the runtime, abstract contracts, prompts and checks.
The examples below are invented test inputs, not coaching report exemplars.
No private recording, annotation, analysis notebook, report, quality sample or
derivative of one is needed to use this workflow. Keep your own input, judgments,
outputs and reviews local. A common version and a capable model make comparisons
possible; they do not guarantee equal wording, correct tactics or equal quality.

## Build an experiment with your own material

The normal entry is a prompt that you paste into a user-started Codex,
Antigravity, Claude Code or other local assistant, following
[the harness guide](../harness-guide.md). API case experiments use the same
runtime and contracts when separately selected and authorized. This evaluator
does not start either entry or grant media-transfer consent.

1. **Prepare the sources.** Keep your POV and same-match replay outside Git.
   Complete your own preparation handoff and validate its exact frozen revision
   with `python -m valorant_prep validate-handoff <absolute-handoff-path>`.
   Use the checked-in probe to enumerate every media stream. Record source
   fingerprints, explicit video/audio stream selections, game version, player
   declarations and gaps. Keep source size and modification time unchanged.
   Audio annotations need original stream/time references, audibility and human
   confirmation scope; a transcript or a voice label does not prove speaker
   identity or that the player heard a call.
2. **Produce comparable evidence.** Start each analysis with
   `python -m valorant_analysis start --handoff <absolute-handoff-path>` and
   retain its `run_path`. Follow the Skill's sampling and packet registration
   rules: 1 FPS for navigation, explicit 4/8 FPS for causal windows, bounded
   native evidence for decisive sub-second claims. Reuse checked evidence with
   matching source, producer and extraction identities across comparisons.
   Preserve separate POV/replay clocks, actual PTS, resolution/encoding, stream
   identity and causal gaps. Freeze the POV assessment before opening replay;
   disclose prior replay or report exposure. Registering packets is not viewing
   their contents. This evaluation command does not perform these media steps.
3. **Select cases before seeing model results.** Create a private suite JSON
   under a new `work/vod-runs/<experiment-id>/` directory using the synthetic
   fixture only as a field reference. Supply your own content from permitted
   evidence, not replacements adapted from a private example report. Freeze
   all selected case IDs, same-match group IDs, information/source cutoffs and
   allowed modalities. State the selection rule, exclusions and prior exposure
   in your local experiment record. Missing or insufficient cases stay in the
   denominator. Split held-out sets by match; overlapping windows or many
   rounds from one match are not independent samples.
4. **Prepare judgments separately.** A user or coach inspects the frozen
   permitted evidence to set `assessability` and the rubric. Use `UNKNOWN` when
   there is no defensible independent label. Assessability is one frozen value
   per case, not an automatic per-plan verdict; record which evidence set makes
   it judgeable or insufficient. B/C corrections must use only original A
   evidence. Supply an independently accepted structured judgment only when
   testing D. Existing model reports are prior outputs, never human gold labels
   simply because a person copied or approved their wording. Retain disagreements
   and missing labels instead of manufacturing agreement.
5. **Freeze the procedure.** Record the checkout revision, tool versions,
   extraction identities and exact prompt/Skill/contract hashes in your local
   experiment record and frozen rules. The evaluator automatically binds its
   own implementation and supplied JSON; it does not hash the entire repository
   or inspect linked files. Freeze planned hosts, requested models/settings,
   repetitions, scope, budget, scoring rubric and all cases before execution.
   Every host receives the same prepared condition payload. A rules or evidence
   change requires a new freeze, not edits to a completed experiment.
6. **Run, score and account.** Use `prepare` for each planned condition. Give
   the running assistant only its prepared task and permitted evidence; keep
   suite scoring labels, other-condition answers and review notes out of its
   context. Record actual capabilities and execution receipts as described
   below. Import completed outputs and explicit gaps, obtain independent user
   and coach reviews, then `evaluate` the entire frozen suite. An unavailable
   host remains `NOT_RUN`; a missing review remains unscored. Inspect differences
   at the evidence and error layer before drawing conclusions about a model.

Changing a case's information boundary, expanding it to replay-stage assessment
or correcting the source material is a new scoped experiment. A scoped case
comparison does not establish acceptance of a complete paired report. Complete
reports still need their factual, tactical and teaching review under the Skill.

## Run the synthetic demonstration

All fixture content and reviewers in `examples/decision-evaluation/` are visibly
SYNTHETIC. There is no recording and no real human review. The fixture freezes
22 plans, each with two cases: all four conditions across five hosts, plus active
and same-final-evidence controls. Only one synthetic case is answered below, so the
result deliberately displays missing runs/scores and full denominators.

From the project root in PowerShell (choose a new output directory on reruns):

```powershell
$evalPython = 'python' # Or the absolute path to your configured Python executable.
$evalDir = 'work/vod-runs/evaluation-synthetic-demo'
& $evalPython -m valorant_analysis.evaluation freeze --suite examples/decision-evaluation/suite.synthetic.json --output "$evalDir/frozen.json"
& $evalPython -m valorant_analysis.evaluation prepare --frozen "$evalDir/frozen.json" --plan codex-A-static --output "$evalDir/package.json"
```

Bind the **synthetic result template** to the actual generated hashes. This
constructs a fixture receipt, not a real execution or assessment:

```powershell
@'
from pathlib import Path
import json
import sys
from valorant_analysis.evaluation import digest
p = Path(sys.argv[1])
package = json.loads((p / 'package.json').read_text(encoding='utf-8'))
result = json.loads(Path('examples/decision-evaluation/results.synthetic.template.json').read_text(encoding='utf-8'))
result['package_manifest_hash'] = package['manifest_hash']
result['runs'][0]['input_hash'] = package['tasks'][0]['input_hash']
result['runs'][0]['receipt']['rules_hash'] = package['rules_hash']
result['scores'][0]['output_hash'] = digest(result['runs'][0]['output'])
with (p / 'results.json').open('x', encoding='utf-8') as stream:
    json.dump(result, stream, indent=2)
'@ | & $evalPython - $evalDir
& $evalPython -m valorant_analysis.evaluation import --frozen "$evalDir/frozen.json" --package "$evalDir/package.json" --results "$evalDir/results.json" --output "$evalDir/imported.json"
& $evalPython -m valorant_analysis.evaluation training --frozen "$evalDir/frozen.json" --records examples/decision-evaluation/training.synthetic.json --output "$evalDir/training.json"
& $evalPython -m valorant_analysis.evaluation evaluate --frozen "$evalDir/frozen.json" --imports "$evalDir/imported.json" --training "$evalDir/training.json" --output "$evalDir/report.json"
& $evalPython -m unittest tests.test_decision_evaluation -v
```

An empty baseline is also useful: omit `--imports` from `evaluate`. Every frozen
plan/case remains in the report as `NOT_RUN`. Each subcommand supports `--help`.
For a separate project data root, place `--project-root <root>` **before** the
subcommand; outputs must still be under that root's `work/vod-runs/`.

## Frozen experiment and access scope

The fixture is the complete v1 input example. `freeze` validates suite role
(`development`, `calibration`, `regression`, `blind`), cases, match identities,
REAL/SYNTHETIC provenance, source fingerprints, source windows/modalities,
source-clock cutoffs, player-information cutoffs, initial evidence, corrections,
fixed judgments when required, rules/rubric and all expected plans/repetitions. Canonical hashes
bind the suite, rules, manifest and current evaluator implementation. Changing
any frozen field or evaluator requires a new freeze; retain prior artifacts.
Hashes detect accidental mutation; they are not signatures or independent proof.

A blind suite must provide `blind_seal` with `sealed: true`, a `custodian`,
`sealed_at`, `held_out_match_policy`, and `prior_exposure: "NONE_DECLARED"` before
freezing. `prepare` only accepts an intact frozen manifest. Holdout separation,
the truth of declarations and access to full local files are not enforceable by
this audit tool. Match IDs and policy make these responsibilities explicit;
the evaluator cannot establish that a human or model never saw the match.

Each evidence record has `evidence_id`, `source_id`, `window_ms`, `modality`,
`available_at_ms`, and `content` (bounded text or a local reference). Material
availability time uses the decision information clock; window/cutoff uses the
source's own clock. A manifest cannot prove alignment or correct content.
Image/audio/video scope and evidence records must also carry the explicit
matching `stream_index`; a different audio or video stream is different input.

Conditions are frozen separately:

| Condition | Delivered intervention |
| --- | --- |
| A | Original permitted evidence |
| B | A plus human/user corrected single-source observations; no new source information |
| C | B plus human/user corrected event/time/information relationships; no new source information |
| D | Accepted structured judgment supplied explicitly for expression only; no new tactical verdict |

Every B/C correction references original A evidence IDs. Every evidence record
must be inside A's allowed source/window/modality and both cutoffs. B references
one source per correction. Unopened replay, another audio track, later-acquired
material or future intervals fail these checks. Extra human intelligence is
stored separately as `EXTRA_INFORMATION_EXCLUDED` and is not delivered in any
condition. Testing extra intelligence requires a distinct new experiment.
The tool cannot detect a lie hidden inside correction prose; a human must verify
that a cited permissible frame/audio actually supports the correction. D is an
intentional additional-judgment intervention, never a perception result.
D supports `static` mode only. Its prepared task has empty `evidence`, `sources`
and `access_scope`, and supplies `fixed_judgment` plus `fixed_judgment_hash`.
It does not reopen media or receive an active acquisition catalog.
Keep D's facts, alternatives, prerequisites, uncertainty, decision/execution/
outcome distinctions and recommendation fixed. Evaluate whether the wording
teaches those judgments clearly and faithfully. A fluent rewrite that adds
blame, removes a condition or changes the judgment is an expression failure.
A suite using only A/B/C need not invent a `fixed_judgment`; a D-only suite need
not invent B/C corrections. Mixed suites must provide what their plans require.

`prepare` uses the exact same task payload across host wrappers when condition,
mode, scope, rules and budget match. Gold assessability labels and extra
information do not enter task content. No host adapter changes the task. The
target model/configuration is only a request. Actual model, configuration,
receipt reference, provenance, scope and exposure are supplied on import.
Unavailable observations remain `UNKNOWN`/`CONFIG_UNVERIFIED`; even present
receipts are `RECEIPT_REPORTED_NOT_INDEPENDENTLY_VERIFIED`.

Before a real run, make a local capability record with the actual host surface,
run/time reference, command result, inspected artifact IDs, modality and known
limits. Check local file reading and Python/FFmpeg execution. For image access,
record an actual image-tool invocation on a permitted frame and an operator
check that the host displayed its content; a filename, image count or model
assertion is insufficient. For audio, record the actual selected track and
working evidence path, or mark audio unavailable and narrow the permitted task.
A synthetic capability probe can test that a tool opens an image; it cannot
establish gameplay perception or tactical accuracy.

Keep the plan's target model/settings separate from the imported receipt's
reported actual model/settings. Record a visible model selector or provider
receipt only when actually observed; preserve `UNKNOWN` otherwise. Even a
populated receipt is editable data, so the evaluator cannot authenticate it or
upgrade it into independently verified configuration. A target mismatch is
reported as `target_match_status`, separately from this verification limit;
`configuration_verification` remains `CONFIG_UNVERIFIED`. New-context and exposure
declarations also require operator discipline: the CLI does not sandbox the
assistant's filesystem, hide files from the host or erase previous context.

Static runs cannot add evidence. Active packages include initial evidence and a
requestable evidence catalog; the operator/shared runtime delivers requested
frozen evidence and the imported output records `final_evidence_ids`. This
module does not execute the acquisition loop or claim evidence was viewed.
To prepare the final-evidence static control, first import the available active
results, including missing cases or their `NOT_RUN` reasons, then run:

```powershell
& $evalPython -m valorant_analysis.evaluation prepare --frozen "$evalDir/frozen.json" --plan codex-A-final --active-import "$evalDir/active-imported.json" --output "$evalDir/final-evidence-package.json"
```

This command requires the separate actual active import named in the command;
the one-case demonstration does not create it. The control receives each case's
same final evidence IDs, matched condition/capability/budget, and the active
import hash. An active case without a completed result remains a pending
`NOT_RUN` case in the control; it is not dropped from the frozen denominator or
given a fabricated final evidence set. A fresh context remains an operator responsibility. Future or
replay-stage assessment needs separately scoped cases, never silently extended
pre-decision access.

When importing this control's actual results, pass the same active import again
so the evaluator rechecks the task content and its origin:

```powershell
& $evalPython -m valorant_analysis.evaluation import --frozen "$evalDir/frozen.json" --package "$evalDir/final-evidence-package.json" --results "$evalDir/final-evidence-results.json" --active-import "$evalDir/active-imported.json" --output "$evalDir/final-evidence-imported.json"
```

This is a later real or synthetic run step; the basic demonstration does not
create `final-evidence-results.json`.

Use three arms to diagnose evidence acquisition: static with the initial A
evidence, active with that same initial evidence and a frozen requestable
catalog, and fresh static with exactly the active run's final evidence. Keep
task, condition, case population, model/settings, capability, tool rules and
planned budgets matched within a host; log actual images, bytes, tool rounds
and time. The final static arm receives evidence, not the active answer,
dialogue or reasoning. Predefine how costs are counted so it is clear which
costs belong to acquisition and which to analysis. Unknown costs stay unknown.
The active loop may request only catalogued evidence inside the original
scope. A useful request outside that catalog is a recorded gap for a new
experiment, not permission to enlarge the current arm.

## Actual outputs and independent scoring

Results bind the package manifest and each task input hash. `runs` may be
omitted for missing cases or record `NOT_RUN` with a reason. Completed runs
require an `author_id`, structured `output`, actual `receipt`, final evidence IDs
and actual cost fields (images, bytes, tool rounds, elapsed seconds; UNKNOWN is
allowed). This v1 tool validates structure and lineage, not arbitrary prose or
provider responses. Preserve prose inside the structured output if useful.
For D, the actual receipt's `access_scope` and run's `final_evidence_ids` are
empty, matching its expression-only task; do not copy A's media access receipt.

Scores bind the output hash and independently declared reviewer identity/type,
receipt and rationale. A/B/C use four booleans: `serious_error`, `valid_conclusion`,
`appropriate_retention`, `feasible_recommendation`. The frozen rubric defines
their meaning. D uses `serious_error`, `judgment_fidelity`, `no_added_claims` and
`useful_expression`, plus `fixed_judgment_hash` matching the prepared judgment.
It reports expression metrics separately from A/B/C tactical metrics. Self-review
under the same author ID is rejected, but distinct
IDs cannot authenticate real independence. Multiple reviewer disagreements
remain visible. The report separates human, user and model scores; it never
treats model votes as human judgments or compares literal sentence equality.

For a mechanical D demonstration, use
`examples/decision-evaluation/results.expression.synthetic.template.json` with
a prepared `codex-D-static` package. Bind package/input/rules/output hashes as
above and copy `fixed_judgment_hash` from that task into its score. This fixture
is an invented expression test, not a real report or a human quality sample.

Use separate reviewer forms for the player's experience and the coach's
assessment. The player can assess whether the explanation is understandable,
matches their available information and suggests practicable next actions. The
coach checks source-supported facts, event identity, feasible alternatives,
information timing, utility/resource prerequisites and tactical reasoning.
Neither role should replace unavailable evidence with memory without explicitly
classifying it as extra information. Keep role, competence, prior exposure and
conflicts in the local review receipt. Distinct IDs alone do not establish
independence; a person who authored the correction or judgment is not an
independent validator of that intervention merely under another ID.

Freeze how the condition's booleans are applied before scoring. For each applicable
decision, reviewers cite the exact output passage and evidence IDs in their
rationale. `serious_error` captures harmful unsupported conclusions, including
wrong identity/event, hindsight blame or infeasible unconditional advice.
`valid_conclusion` asks whether an assessable case receives a supported judgment,
not whether its result was a win. `appropriate_retention` asks whether material
uncertainty is retained with a useful limit or evidence question; refusing every
case does not earn valid coverage. `feasible_recommendation` checks the action's
prerequisites and applicability, not eloquence. When a reviewer cannot assess a
case, leave the score missing with a recorded reason rather than entering four
false values as a substitute for an absent review.

Present the same output revision to each reviewer, without host identity or
other reviews where practical, and collect initial reviews independently.
Preserve those records if an adjudication discussion follows. A later informed
review is not a second blind vote. User and coach judgments remain separate;
model review can identify questions but cannot supply missing human acceptance.

## Locate the error before attributing a quality gap

Use the earliest supported failure as a starting point, then record downstream
effects and uncertainty. A single output can have multiple failures. The
following is a review procedure, not an automatic classifier or proof of cause:

| Layer | Evidence check and next action |
| --- | --- |
| Input insufficient | Is the decisive source, time window, HUD state or audible track available within the permitted scope? Distinguish absent media, unavailable tools, unreviewed material and a truncated extraction. Retain the dependent uncertainty; request a bounded missing window when the experiment permits it. |
| Extraction/tool error | Do source/stream identity, actual PTS, resolution, producer/config hashes and packet references match the intended evidence? Repair the tool or linkage and freeze a new experiment when supplied evidence changes. Do not label a wrong frame or track as model reasoning failure. |
| Single-source observation | Can a human locate the claimed fact in the exact permitted frame/audio? B corrects only supported reading of A's original evidence; it cannot insert a replay position, later outcome or remembered call. Compare whether the dependent judgment changes. |
| Cross-source relationship | Do source clocks, event identity, round/score, action sequence and information availability support the claimed relation? C can repair the relation using the same A evidence. Similar scenery or one fixed offset does not establish paired identity. |
| Tactical reasoning | Given corrected observations and relationships, are alternatives feasible under the player's information, resources and timing? Check decision, execution and outcome separately. Remaining disagreement may be tactical uncertainty; document the competing reasoning and missing premise. |
| Expression/teaching | Given D's fixed accepted judgment, does the report preserve uncertainty, conditions and evidence while explaining what to practise? Lost prerequisites, invented blame, inconsistency or unclear instructions are expression defects even when the JSON validates. |

For each diagnosis record the affected claim, evidence IDs, reviewer rationale,
what was checked, what remains unresolved and the smallest useful correction or
evidence request. A/B/C changes support localization of a weakness; they are
coupled interventions and are not additive estimates of each layer's causal
contribution. More fluent D text cannot establish that A observed correctly.

An optional score `diagnosis` stores `earliest_error_layer`, `evidence_ids` and
`rationale`. Allowed layers are `INPUT_INSUFFICIENT`, `TOOL_EVIDENCE`,
`SINGLE_SOURCE_OBSERVATION`, `CROSS_SOURCE_RELATION`, `MODEL_REASONING`,
`REPORT_EXPRESSION`, `NONE` and `UNKNOWN`. Its evidence IDs must be in the actual
run's final input. Use `UNKNOWN` when the cause cannot be localized, rather than
guessing from the result. The report counts these reviewer diagnoses and lists
missing diagnoses; the labels remain reviewer declarations, not tool-derived
causal findings. Additional downstream effects can remain in the rationale.

## Read the denominators and comparisons

Every plan uses **all frozen cases**. Report rows split REAL/SYNTHETIC and reviewer
type, list missing runs and scores, count correlated windows and unique matches,
and use frozen judgeable/insufficient case denominators. Unknown assessability
is separately listed. Error fractions include missingness bounds, not statistical
confidence intervals: unscored outputs are not zero-error successes. Valid
coverage and appropriate retention require reviewer agreement, while any
reviewer's serious-error flag is retained. No 12-case/80% or other acceptance
threshold is hardcoded. A group with no completed runs is `NOT_RUN`; a group
with completed outputs but no scores is `NOT_ASSESSED`. Scored rows remain
descriptive, and `coaching_certification` always remains `NOT_ASSESSED`.

Read error count and valid coverage together with missing runs, missing scores,
unknown assessability, reviewer disagreement and the number of distinct matches.
Report the frozen count before any successful-only fraction. Missingness bounds
show how unscored cases could alter a fraction; they do not make one match into
multiple independent trials. Before claiming generalization, plan held-out
matches, adequate independent human labels and an appropriate analysis of
match-level dependence. The current report supplies accounting, not that study.

Comparisons check condition, planned scope/budget, actual scope/rules, final
evidence set, recorded configuration/exposure and known budget usage. Mismatches
produce `NOT_COMPARABLE` with reasons. A compatible record is only
`AUDIT_COMPATIBLE_ONLY`, not authenticated access isolation or a causal finding.
Within the same host, different reported actual models or configurations make
the intervention comparison non-comparable. Across hosts, different models may
be the explicitly chosen comparison, but any conclusion then concerns the
observed host/model combination, not a host effect isolated from model choice.
Unknown configuration or exposure remains an unresolved comparison limitation.
Comparisons that change sampling mode require the same reported actual host,
model and configuration; a mode change across hosts cannot isolate acquisition.
Static versus active runs with different final evidence are explicitly flagged;
use the same-final-evidence control to separate acquisition from having more
material. A/B/C differences are diagnostic interventions and must not be summed
as independent causal contributions. D must be interpreted separately.

## Subsequent training opportunities

`training` imports aggregates with distinct match/player/action/period keys,
REAL/SYNTHETIC and reviewer provenance, eligibility rule, applicability,
evidence reference, eligible opportunities, successful actions and misapplications.
The numerator cannot exceed opportunities; duplicate opportunity aggregates
across files are rejected. `evaluate --training ...` groups before/after/control
and eligibility/applicability separately. It does not use kills as a denominator,
pool incompatible conditions, infer causality, or certify training effectiveness.
Without real subsequent data the status is `NOT_ASSESSED`; even real records are
descriptive and `causal_training_effect` remains `NOT_ASSESSED`.

Before follow-up, define when the recommended action is applicable, what counts
as an eligible opportunity, the observable success metric, training dose and
stop/upgrade condition. Retain an opportunity-level local log so the aggregate
can be checked: match/player/action identity, source window, relevant evidence,
whether the opportunity was eligible, what action was visible and any missing
observation. A missed observation is not an unsuccessful action. Keep valid
counterexamples and misapplications visible. Apply the same eligibility rule to
before, after and any control periods; do not select only kills, wins or clips
where the intended action occurred. Stop or revise the practice when its stated
stop condition is met, and record the reason. This records subsequent behavior;
it does not establish that the report or drill caused improvement.

To retain that log in the imported tracker, an aggregate may include optional
`opportunities`, together with `observable_metrics` and `stop_condition` text.
Each opportunity has `opportunity_id`, `source_id`, `window_ms`,
`evidence_reference`, an `observed_metrics` object, and `eligible`, `success`,
`misapplication` values that are booleans or `UNKNOWN`. Ineligible or unknown
eligibility requires unknown success/misapplication. Aggregate counts must
match the detailed eligible opportunities and observed true outcomes. Duplicate
opportunity IDs for the same match/player/action across periods or imports are
rejected. Detail-backed summaries expose unknown eligibility/outcomes and
success and misapplication fraction missingness bounds. Aggregate-only records remain supported
with `UNKNOWN_AGGREGATE_ONLY` missingness; they cannot establish full observation.
These checks validate accounting, not the truth of a behavioral annotation.
Define eligibility as an opportunity to apply or withhold the protocol, so a
case where its action prerequisites fail can still expose a misapplication.
Do not exclude a misuse merely because the recommended action was inapplicable.

Acceptance established here is limited to deterministic local experiment
accounting and guardrails. It does not establish perception, event identity,
tactical judgment, independent coach quality, actual host performance, player
improvement or external publication authority.
