# Coaching analysis and content review

`coaching-first.v2` separates source evidence, tactical reasoning and player-facing
teaching. It is a workflow contract, not a new `review.json` schema version or an
automatic gameplay-analysis capability.

## One internal notebook, linked evidence

For a new complete paired review, maintain
`work/vod-runs/<match-id>/analysis-notebook.md`. A narrower review may use the same
sections within its existing internal record. Link source manifests, round and
candidate ledgers, assessed windows, alignment and existing `review.json` entries;
do not copy every ledger into another document. Markdown tables or concise prose
are sufficient; no new database or exhaustive per-frame resource annotation is
required. The notebook stays out of share packages.

Record the contract version, source/config/tool identities, model/prompt identity
where applicable, and actual coverage. Keep replay exposure provenance honest:
freeze live judgments before consulting hidden replay information; if already
exposed, label the pass a reconstruction with prior replay exposure.

## 1. People, resources and shared facts

For prepared inputs, link the exact handoff submission/revision and declared
map/roster/side context before visual interpretation. `USER_DECLARED` describes
the declaration's provenance; it is not proof of a visually observed game state.
Keep the stable ally/enemy IDs across halves and distinguish the recorder from a
temporarily spectated agent. Preserve declared/visible conflicts and their effect
on dependent claims. Reuse original human voice confirmations with their exact
scope; automatic target identities remain inferred and require report eligibility.
See [prepared-handoff.md](prepared-handoff.md) for integrity and adapter rules.

Establish ten stable match-local player IDs, team and agent before complete-match
tactical synthesis. Use pseudonyms and explicit unknown/unresolved entries where
identity is obscured. The official agent role, the composition's needed function,
and the role actually performed in a round are separate concepts. A player's
position on a scoreboard or replay HUD is not a stable identity by itself.

At round starts and selected decision transitions, record relevant observable
weapons/ammunition, health/armor, utility, ultimate availability, economy, time and
objective state. Do not reconstruct invisible resources from the final result or
assume ten complete resource snapshots are always available. A missing resource
blocks a conclusion only when that conclusion depends on it.

Keep one shared fact register for disputed or reused facts, such as agent/weapon
identity, kill ownership, ultimate state, score and dynamic map geometry. Each
fact/claim has a stable ID, content/value, `OBSERVED`/`INFERRED`/`UNVERIFIED`, source
ID, millisecond window and resolving evidence references. Preserve conflicts and
superseded values. Both reports, captions and interactive explanations refer to
this register; reuse must not promote an unknown into a fact. A report assertion
and a screenshot disagreeing triggers verification, not a silent name replacement.

Game-mechanic knowledge has its own source URL/title, published version/date,
checked date and applicability to the VOD. An official description establishes a
mechanic, not whether it occurred in this round. Exact timers and resource values
need version-compatible evidence. Public documentation lookup does not authorize
uploading local evidence.

## 2. Causal decisions and feasible alternatives

For each selected case, trace the useful causal chain, without a fixed node count:

`setup/information -> contact/utility -> changed state -> decision -> outcome`

Attach the relevant round, live/replay windows and alignment references. Preserve
the live assessment separately from the replay update. Explain what changed the
choice: map routes and wall/door/smoke state, available resources, information,
teammate task and sight line, opponent action, time and objective. Keep visible
facts, possible intent, decision quality, execution and result distinguishable.

For a proposed alternative, check that the player could reasonably choose it with
their information and available time/resources. Explain the tradeoff and at least
one condition under which the recommendation would change. An ability analysis
must connect an effect to a player's opportunity or constraint and the required
teammate follow-up. A revive with a time-limited continuation condition cannot be
judged only by survival safety. Do not turn a useful practice limit, such as
breaking contact after a burst, into an unconditional rule for ranked play.

## 3. Close material evidence gaps

Maintain a short gap list only for questions that affect an assessment, alternative
or training priority. Record the question, affected claim IDs, source/window,
reason and disposition:

| Reason | Required action |
|---|---|
| `NOT_YET_REVIEWED` | Inspect the available relevant interval before finalizing the dependent claim. |
| `WINDOW_TOO_SHORT` | Extend through the causal setup and outcome on each source's own clock; more FPS alone does not close this gap. |
| `SOURCE_UNAVAILABLE` | Record which required interval is absent/unavailable; narrow or omit the dependent conclusion. |
| `TOOL_UNAVAILABLE` | Preserve the actual HOLD reason and identify the missing capability. Do not invent a successful fallback. |
| `AMBIGUOUS_AFTER_REVIEW` | Record what was checked and the remaining alternatives; explain the material uncertainty beside the judgment. |

If a resource or ultimate sequence continues after the sampled window, check the
source duration and round continuation before declaring missing footage. Prioritize
the shortest extension that can resolve the question, then inspect its outcome;
do not endlessly densify the full match. If the full causal phase needs a longer
window, allow it at ordinary density. Native upgrades remain bounded by the media
contract and are used only for decisive sub-second ordering.

Resolve gaps that can be resolved with the available authorized local capability.
If blocked, withhold or narrow the affected claim, retain its disposition, and
finish unaffected useful analysis. A report with a material unreviewed dependency
cannot be presented as a completed assessment of that case; a narrowed deliverable
must be named and described as narrowed. Unknown economy in an irrelevant round
does not block an otherwise supported lesson.

## 4. Whole-match synthesis

After individual cases, explain the meaningful score/half/phase transitions using
the assessed round ledger. Connect opening plans, first contact, information and
resource changes, commitment/rotation, objective conversion and subsequent economy
only where the evidence supports those links. Score correlation is not causation.

Check opponent actions and possible adjustments across comparable rounds. Separate
observed changes from inferred adaptation and competing explanations such as
weapons, ultimates, side or map state. Do not invent an opponent plan to make a
story complete. Explain when a local symptom such as an unavailable trade line was
caused by route choice, utility timing, resource mismatch or the opponent; if the
cause is unresolved, say so. Avoid forcing every case into the same diagnosis.

Patterns need the full assessed opportunity set, support across at least two known
rounds and searched counterexamples. Describe rates as belonging to that assessed
set, not the whole match unless coverage supports it. Keep positive templates and
conditions where the proposed fix would be counterproductive.

## 5. Edit for the player

Lead with the most useful match conclusion. Personal cases explain the focal
player's information, decision and agent use; team cases explain division of work,
routes, resources, timing and adaptation. Reuse facts, but do not duplicate the same
paragraphs as a second report. When both discuss a case, each must add its own
decision lesson; otherwise cross-reference it.

Use the round index for navigation, cases for causal explanation, synthesis for
cross-round meaning and training for a small number of actions. Avoid restating
the same advice in every section. Choose case and protocol counts by evidence and
teaching value. Put the detailed method, status labels and evidence IDs in an
appendix/collapsed view; keep case timecodes and material uncertainty visible.
Every substantive assertion must still resolve through the case/claim mapping.

Each coaching board must answer a tactical question: relevant players, lines of
sight cut by utility, route ownership, the decision transition or a feasible
alternative. Mark observed positions separately from proposed movement/lines;
arrows illustrating an option are not proof that anyone moved that way. Use
readable HUD details only when needed. Identity-check boards normally belong in
the method appendix, not among the principal teaching cases.

Each drill/protocol names a trigger, responsible player/role, action, observable
metric, dose and stop/change condition. Prefer a few actions a player can apply
next match. Allow fewer when evidence is weak; do not manufacture a protocol quota.

## 6. Content review of the actual revision

After drafting, perform a separate reading pass over both reports and their
captions/interactive explanations. An independent reviewer is useful when
available; name whether the review was by the author, another Agent or a human.
This is a reasoning/editorial review, not automatic semantic certification.

Record three short decisions in the notebook using `PASS`, `REVISE` or
`UNVERIFIED`, with checked case IDs, findings, unresolved dependencies and reviewer:

1. **Factual consistency:** do agent, weapon, kill attribution, abilities, map,
   timecodes, labels and uncertainty agree across the shared fact register and all
   variants? Resolve contradictions before final export. Check revised facts
   against the cited evidence, not against another report's confident wording.
2. **Tactical validity:** do the explanations depend on this match's map, dynamic
   state, composition and resources? Would replacing the map or agent leave the
   advice unchanged? Are alternatives feasible under live information, ability
   timers and objective constraints? Distinguish general training from a specific
   tactical finding. A coherent paragraph alone does not establish correctness.
3. **Teaching usefulness:** can a reader explain the decision turning point and
   say “when this condition appears, I change this action”? Do figures explain it,
   and does each section add information? Remove duplicate diagnoses and empty
   detail before increasing length.

Bind the review to the exact report and caption/HTML revision with relative paths
and SHA-256 of the small reviewed artifacts. After an edit, rereview affected
findings and refresh their hashes; a signature over an older draft is insufficient.
These hashes do not require hashing the source VOD. Keep internal review records
out of the share package; put only a concise reader-relevant limitation in it.

All three content decisions must pass for a new complete `coaching-first.v2`
delivery, followed by the export QA in `share-package-contract.md`. A legitimate
scoped unknown can remain if no presented conclusion depends on resolving it.
`REVISE` means fix the affected draft; `UNVERIFIED` means the required review or
evidence is missing. Neither may be silently replaced by package-validator PASS.

## Development regression examples

Use a small set of verified, bounded cases for later rule/model revisions. The
current consultation nominates weapon identity, time-limited revival, shared kill
ownership, an audio-dependent interpretation and a positive/negative decision pair.
These nominations are not accepted fact gold. Store source windows and reviewed
facts locally only when actually checked. Old reports demonstrate writing style,
not truth, and edited special-rule matches do not establish ranked-match tactics.
Do not expose the sealed blind fixture to tune these examples. Rule inspection or
synthetic forward testing does not mean a real VOD has been reanalyzed.
