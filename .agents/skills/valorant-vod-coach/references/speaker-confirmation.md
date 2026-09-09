# Single mixed-track speaker confirmation

## Capability boundary

Keep three tasks separate:

- **transcription:** what was said and when;
- **diarization:** which segments may share one anonymous voice cluster;
- **identity attribution:** which confirmed person produced a segment.

A single mixed track cannot be restored to the original independent player
channels. Separation, denoising, diarization, or voice similarity can improve a
candidate but cannot name a player. Keep source-level fields as
`audio.mode=SINGLE_MIXED` and `speaker_attribution=UNKNOWN`; store confirmed names
only on a segment or match-local cluster mapping.

The legacy `scripts/extract_evidence.py` audio/communication path returns
`HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED`; the workflow below is a capability contract,
not evidence that transcription or listening has been completed. The separate
`valorant_prep.speech` path has its own actual capability/audio manifests; consume
only a validated frozen handoff as described in [prepared-handoff.md](prepared-handoff.md).
Neither a dependency installation nor handoff validity proves real-model timing,
transcription or attribution acceptance. Preserve the legacy extractor's
HOLD and report communication coverage as `NOT_ASSESSED` for a run without
calibrated audio evidence. Do not bypass the gate by relabelling a metadata probe,
inventing a transcript, silently downloading ASR tools, or sending audio to a
service.

Unconfirmed speaker identity does not itself block anonymous content analysis.
Existing local, source-timed and verified excerpts may be reused when their
source/config/tool identities and audibility checks still match. If none exist,
a future bounded local calibration/listening task may prepare selected excerpts
and validate a supported path; planning that task does not complete it or clear
the extractor's HOLD. Read [coaching-analysis.md](coaching-analysis.md) for the
distinction between unreviewed material, unavailable evidence, and runtime gaps.

## Minimal local workflow

Execute these steps only through a working local path whose source timing and
audibility can be checked. They do not make the current extractor's audio request
supported; keep its actual HOLD until that implementation is available.

1. Probe every audio stream/channel and preserve source timestamps.
2. Extract selected audio locally; do not upload it.
3. Produce a timestamped transcript without identities.
4. Only when useful, produce anonymous clusters `S01/S02/...`; mark simultaneous
   voices `OVERLAP`. Anonymous content analysis does not require clustering.
5. Keep only tactically relevant segments in the confirmation queue.
6. Recommend one clean representative sample per useful unlabelled voice; a
   replacement sample replaces that recommendation, not a minimum sample quota.
7. Let the user choose a stable ally participant, game voice, multiple speakers,
   other voice or unknown. The current confirmation action states that it applies
   to this match's similar speech; one click includes that scope. Reuse an existing
   submitted confirmation instead of asking again.
8. Propagate eligible match-local candidates from human anchors; automatic targets
   remain `INFERRED_FROM_USER_ANCHOR`, with policy acceptance and report eligibility
   recorded separately. Never force five voices or infer the remaining teammate.
9. Offer additional high-value corrections optionally. Reject, revoke and correct
   actions invalidate dependent assignments; conflicts demote identity. Completion
   remains available with unknown voices and without emptying a confirmation queue.

This should require only a small set of confirmation cards, not sentence-by-sentence
annotation. Never force ambiguous, very short, shouted, masked, or overlapping
speech into a named cluster.

Steps that assign names are optional unless a named claim is necessary. Keep
`UNKNOWN` speakers for otherwise supported tactical content; do not make name
confirmation a prerequisite for understanding an audible call and its timing.

## Evidence states

Store transcript and identity evidence independently:

```text
source_vod
start_ms
end_ms
transcript
transcript_status
anonymous_speaker_id
diarization_status
person_id
identity_status
identity_scope
confirmation_evidence
tactical_event_ref
```

Use `HUMAN_VERIFIED`, `ASR_CLEAR`, `ASR_UNCERTAIN`, or `INAUDIBLE` for transcript
status; `AUTO_CLUSTER_HIGH`, `AUTO_CLUSTER_LOW`, `OVERLAP`, or `UNKNOWN` for
diarization. Prep identity distinguishes `USER_CONFIRMED_ANCHOR`,
`INFERRED_FROM_USER_ANCHOR`, `UNKNOWN`, and `CONFLICT`. The legacy report adapter
uses `MANUAL_USER_CONFIRMATION` for the exact human-confirmed segment and also
accepts `CANDIDATE_FROM_ENROLLED_REFERENCE` as an unconfirmed candidate. Only a
traceable manual original-window identity or policy-validated inferred identity
supports a name in the report. An unvalidated inference remains anonymous in prose.

Voice similarity, accent, volume, role-appropriate content, map position, or a
repeated cluster id may nominate a candidate but never establish identity. A user-
approved reference sample or visible voice-activity indicator can strengthen the
candidate. A named inferred claim requires the validated-policy and evidence gates
in [prepared-handoff.md](prepared-handoff.md), and stays explicitly inferred.
An old THIS_SEGMENT confirmation never gains match-wide scope by migration.

## Optional target-speaker extraction

A local target-speaker extraction model may use a user-approved reference sample
to enhance or isolate candidate speech before transcription and diarization. Treat
its output as a derived analysis asset and its match as
`CANDIDATE_FROM_ENROLLED_REFERENCE`, not identity proof. Record model/version,
reference id, source window, output window, and confidence. Preserve the original
mix as the evidentiary source and re-check important wording against it.

Do not store reusable voiceprints, embeddings, or enrolment recordings in the
Skill, Git, reports, or a synced project directory. Persistent enrolment requires
the speaker's consent, local private storage, an expiry/deletion choice, and a new
one-click match confirmation for each recording session.

## Communication-event analysis

For every key event separately assess:

1. when information became visible or audible to the focal player;
2. the audible wording and timestamp;
3. confirmed or unknown speaker identity;
4. objective correctness using replay;
5. whether the inference was reasonable with information available at the time;
6. whether wording was sufficient and actionable;
7. visible team response, without claiming everyone heard or understood it;
8. outcome, without using outcome as proof of communication quality.

Replay may verify the call's content. It does not verify the speaker identity,
audibility for every teammate, understanding, or causation. If gunfire masks a
segment, write `UNVERIFIED`; never turn it into “nobody called”.

A visible formation gap does not prove a missing or incomplete spoken plan.
Without assessed audio, describe the visible gap and keep possible communication
causes as unverified alternatives. The player report should explain confirmed
content and its decision relevance in ordinary language, keeping detailed segment
and identity records internal. Preserve any audio uncertainty that would change
the coaching judgment, and apply the share package's separate privacy rules to
quoted speech.

## Confirmation card

```text
Anonymous speaker: S02
Recommended clip: [play / pause] [listen again] [view source frame]
Source time: 00:04:12 (round shown only when already reliably known)
Candidate transcript: ...
Identity: [ally participant] [game voice] [multiple] [other] [unknown]
[Confirm and use for this match's similar speech]
[Replace this recommendation] [Skip] [Finish with the rest unknown]
```

Future-match enrolment is outside this confirmation action. Transcript content,
human/game/other source type and participant identity remain independent; unknown
identity does not prohibit reliable anonymous communication-content analysis.
