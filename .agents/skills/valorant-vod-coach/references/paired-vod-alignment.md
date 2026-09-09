# First-person and replay alignment

## Purpose

Use the first-person recording to preserve what the player could actually see,
hear, and communicate. Use the global replay to reconstruct the actual team and
enemy state. Their timestamps are independent evidence coordinates.

## Never assume a fixed offset

Replay acceleration, skipped buy time, pauses, seeking, and camera changes make a
single arithmetic offset invalid. Align semantically, first by round and then by
event. Do not require equal event duration between sources.

Use anchors in this order:

1. replay `N/total`, score before and after, side, and result banner;
2. buy-to-live transition, spike state, site, and alive count;
3. lineup, weapon/economy/health state, kill feed, and named player;
4. distinctive utility, ultimate, plant, defuse, or clutch sequence;
5. camera position or similar scenery only as supporting evidence.

A confirmed round needs at least two independent strong anchors. If anchors
conflict or only scenery matches, keep it `UNVERIFIED`.

For every mapped event store a stable id, round id, separate live and replay
millisecond windows, anchors, confidence, conflicts, and any replay speed or seek
discontinuity. Preserve unmapped rounds and events instead of forcing a match.

## Three-pass review

### Pass A: freeze the first-person judgment

Before reviewing hidden replay information, including replay navigation frames, record:

- what information was available and when;
- plausible beliefs and options at the time;
- decision quality, execution quality, and outcome as separate fields;
- missing audio, occluded HUD, and off-screen state as unknowns.

If the reviewer has already seen replay information or a prior paired report,
record that exposure and label the pass a reconstruction. A written ordering alone
does not establish a frozen or blinded first-person judgment.

### Pass B: reconstruct actual state from replay

Record actual positions, sight lines, spacing, utility coverage, trade windows,
objective state, rotations, and available resources. This describes the world; it
does not describe what the player knew.

### Pass C: compare without hindsight leakage

Give the replay one of four effects on the frozen judgment:

- `CONFIRMS`: actual state supports the original explanation.
- `REFINES`: the main judgment remains, but its mechanism or responsibility changes.
- `CONTRADICTS`: global evidence disproves a factual premise of the first-person reconstruction.
- `NO_CHANGE`: replay adds context but does not alter the judgment.

Then classify information-bound decision quality:

- `REASONABLE_AND_SUFFICIENT`
- `REASONABLE_BUT_INCOMPLETE`
- `INFORMATION_LIMITED`
- `MISREAD_AVAILABLE_INFORMATION`
- `DECISION_SOUND_EXECUTION_FAILED`
- `UNVERIFIED`

A hidden setup that produces a bad outcome can still leave the original decision
reasonable. Hidden enemies do not excuse ignoring visible utility, kill feed,
confirmed deaths, or an audible verified call. Replay can prove that a threat
existed; it cannot prove that the player knew it existed.

## Reporting

For each paired event explain the live-information judgment before its replay
update. Keep the information-bound classification, both source-local windows and
alignment evidence ID in the internal record and share-safe appendix mapping;
they need not become repeated status lines in player prose. Keep uncertainty that
changes the judgment beside it. Save the round/event mapping as a separate
alignment manifest so later personal, team, and communication reports can reuse it
without decoding the full recordings again.
