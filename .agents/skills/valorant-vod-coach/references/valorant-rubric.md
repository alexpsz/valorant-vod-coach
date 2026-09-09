# VALORANT first-person coaching rubric

## Rating semantics

Do not compute an overall player score. Each rubric item has two independent fields:

- `coverage_status`: `ASSESSED`, `PARTIALLY_ASSESSED`, or `NOT_ASSESSED`.
- `rating`: `STRENGTH`, `MIXED`, `PRIORITY`, or `INSUFFICIENT_EVIDENCE`.

`NOT_ASSESSED` means the opportunity set was not reviewed. `INSUFFICIENT_EVIDENCE` means it was considered but the available material could not support a rating. Every other rating cites evidence.

Always separate:

- decision quality under information available at the time;
- execution of that decision;
- observed result.

The shared causal model from the two successful analyses is: aim executes an engagement, while geometry, information, timing and team synchronization generate the conditions of that engagement.

For `coaching-first.v2`, use these dimensions to investigate the match, not as a
mandatory sequence of player-facing scorecards. Keep detailed assessments in the
internal record described by [coaching-analysis.md](coaching-analysis.md). The
reader should encounter the decision turning point, its constraints, and a
feasible next action before the audit details.

Before a weapon- or agent-dependent recommendation, confirm the relevant identity
and resource state. Separate official agent role, composition function, and the
actual round task. A weapon silhouette, magazine value, and reload sequence that
disagree trigger identity review; a confident weapon name must not propagate
through training advice while that conflict is unresolved.

## Seven engagement dimensions

### 1. Engagement geometry `ENGAGEMENT_GEOMETRY`

Inspect the first body exposure, visible simultaneous angles, distance to cover, retreat path, weapon-distance fit, and whether the player creates serialized 1v1s or exposes to multiple visible threats.

First-person evidence may support visible cover and revealed sight lines. It cannot establish off-screen sight lines or a globally best position.

### 2. Crosshair pre-placement `CROSSHAIR_PREPLACEMENT`

Inspect height, horizontal displacement from the next plausible appearance, clearing order, and whether movement preserves a ready-to-fire placement.

Use coarse frames only to nominate candidates. Quantitative correction or timing claims require dense/native evidence.

### 3. Fire discipline `FIRE_DISCIPLINE`

Inspect first-shot conditions, tap/burst/spray choice, reset interval, distance fit, ammunition state and whether the player continues a low-probability exposure.

Stop timing, first-shot order and movement-while-firing claims require native frames or input telemetry. Without them, mark the claim `UNVERIFIED`.

Fixed burst counts can be a temporary drill constraint, not an unconditional
match rule. Explain the range, weapon, available target window, and time pressure
under which continuing or ending the exposure makes sense.

### 4. Post-kill reset `POST_KILL_RESET`

Inspect return to cover, crosshair reset, reposition, reload and preparation for the next revealed threat. Compare reset timing with the next visible threat window.

Consider ammunition, visible cover, sound exposure and teammate coverage before calling a reload or reposition wrong.

Do not prescribe retreat after every kill. Compare the next contact opportunity,
trade support, objective deadline, and any active ability timer. Distinguish a
habit-correction exercise from the choice recommended in the actual round.

### 5. Target serialization `TARGET_SERIALIZATION`

Inspect whether the player finishes one threat before switching, avoids oscillating between unresolved revealed targets, and minimizes crosshair travel.

Only revealed targets belong to the first-person target set. Do not add off-screen players known from later replay.

### 6. Trade network `TRADE_NETWORK`

Inspect visible teammate spacing, shared line of sight, difference in contact time, first/second gunline overlap, and visible trade windows.

First-person conclusions are commonly `INFERRED`. “No trade occurred” does not prove refusal or error; an off-screen player may be blocked, flashed, fighting another angle, or lack line of sight.

### 7. Health and resource management `HEALTH_RESOURCE_MANAGEMENT`

Inspect health, armor, ammunition, utility, weapon, economy and time as constraints on acceptable risk. Consider whether a low-health player converts value through information, bait, crossfire, delay, save, or safe utility.

If HUD/resource state is unreadable, mark the item `INSUFFICIENT_EVIDENCE` or `NOT_ASSESSED` as appropriate.

## Additional analysis lanes

### Information `INFORMATION`

Timestamp when visual contact, footsteps, utility, kill feed, minimap or an audible call becomes available. Distinguish availability from attention and from visible behavioral response. Attention is usually inferred.

### Information-call-behavior `COMMS_CHAIN`

Record each stage independently:

1. information availability and source time;
2. audible call and shortest necessary transcript;
3. visible response and source time;
4. causal assessment, confidence and alternative explanation.

On a single mixed stream, the speaker is `unknown` unless manually confirmed. Missing stages remain `UNVERIFIED`.

### Decision and macro `DECISION_MACRO`

Evaluate plausible choices under visible player count, time, resources and objective state: hold, rotate, save, chase, retake, plant/post-plant, or disengage. Unknown score/round continuity stays unknown.

### Ability and resource value `ABILITY_RESOURCE`

Evaluate space, information, delay, isolation, safe retreat and teammate enablement, not just kills. Missing placement UI or unclear HUD reduces the conclusion level.

For a consequential ability, explain whose options it changes, which sight line or
area it controls, when the opportunity starts and expires, who must act during
it, and what happens if that player acts early or late. Include teammate and enemy
utility interactions. A generic agent biography does not satisfy this analysis.

Verify a changeable mechanic against an official primary source when it changes
the advice, retaining version applicability separately from observed VOD facts.
For Clove's self-revival, the assessment must check the applicable requirement
and deadline for sustaining the second life, opportunities for a kill or damage
assist, available teammate support, and objective value even if revival cannot
be sustained. Confirm the mechanic for the recording before asserting its exact
timer. Merely staying behind cover is not a complete resource-value criterion.
If a selected window ends before the second life or other decisive ability phase,
treat it as an analysis gap and follow the bounded follow-up rule in
[coaching-analysis.md](coaching-analysis.md); do not describe it as missing source
footage without checking that distinction.

### Technical `TECHNICAL`

Technical claims require matching telemetry. Video may show a symptom, but cannot identify network loss, server registration, input latency or exact velocity as the cause.

## Pattern priority

Do not use pseudo-precise numeric grades. Rank at most three patterns using:

| Axis | Lower | Higher |
|---|---|---|
| Recurrence | 2 supported opportunities | repeated across rounds/matches |
| Impact | local efficiency | changes player-count/round structure |
| Evidence | mostly inference | native frames, confirmed audio, or multi-source agreement |
| Trainability | vague/general | one observable behavior can change next match |

The opportunity denominator and counterexamples remain inspectable in the internal
record and appendix. State the scope of recurrence naturally in the body whenever
it affects the recommendation. Supporting events must span at least two known
rounds; repeated clips from one round remain one case. A dramatic death is not
automatically P1. Native frames are stronger for a sub-second claim, not a general
ranking advantage over well-matched map, resource, or audio evidence.

## Profile mapping

### Daily review

Use a compact result with a small set of key cases, up to three evidence-ranked
priorities, and feasible measurable training actions. Do not fill an unassessed
dimension to complete a table. Communication chains require calibrated captured
audio. The existing machine-readable review retains its schema/profile
cardinalities until a versioned schema migration; consult
[report-contract.md](report-contract.md) rather than treating player-view brevity
as permission to bypass a validator.

### Deep dive

Retain full coverage, selection, evidence, and reproducibility records internally.
Use the player report to connect round phases, economic/resource changes,
opponent responses, and viable alternatives. Expand only dimensions that help
explain these decisions. Standalone deep-dive export adapters remain optional;
the paired complete-share profile follows
[share-package-contract.md](share-package-contract.md) for required artifacts.
