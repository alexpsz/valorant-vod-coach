# Multi-Target-Speaker-Extraction adapter

## Role in this Skill

The user-maintained
[Multi-Target-Speaker-Extraction](https://github.com/alexpsz/Multi-Target-Speaker-Extraction)
may be used as an optional local candidate layer after explicit authorization. It
does not replace [speaker-confirmation.md](speaker-confirmation.md).

The current repository uses Silero VAD to locate speech, TitaNet-Large embeddings
to compare each segment with averaged enrolment embeddings, selects one top match,
applies a threshold, and cuts that window from the original mix. Treat its output
as `CANDIDATE_FROM_ENROLLED_REFERENCE` only.

It does not establish:

- unknown-speaker diarization;
- multi-label or overlap attribution;
- clean neural source separation;
- ASR transcription;
- a real-world person's identity.

A VAD segment containing two speakers may still be assigned one top candidate and
the extracted WAV still contains all mixed audio in that time window.

## Minimal integration

1. FFmpeg exports the selected MKV audio stream to timestamp-preserving local PCM
   WAV under `work/vod-runs/<source-id>/`.
2. Keep MTSE in its own version-locked environment. Do not install NeMo/PyTorch
   into this project or download models without user permission.
3. Use user-approved clean enrolment samples. Record an opaque enrolment version or
   fingerprint, never copy voiceprints into the Skill, Git, report, or synced tree.
4. Run MTSE and retain source start/end time, candidate id, score, model id,
   threshold, and dependency/tool version.
5. Mark character voice lines, heavy effects, overlap, and low separation as
   `OVERLAP_OR_AMBIGUOUS` or `UNKNOWN`.
6. Recommend one clean candidate per useful target. The current match-local
   confirmation action includes similar-speech propagation; extra examples are
   optional. Keep the original confirmed anchor separate from inferred targets,
   and respect an older confirmation's narrower scope.
7. Re-check tactically decisive wording against the original mix, then join the
   confirmed segment to the paired event timeline.

If unknown teammates must be discovered, run a real anonymous diarization stage
before identity mapping. MTSE can then nominate an enrolment match for a cluster or
segment; it still cannot finalize the name.

## Recommended bounded enhancement

Before relying on the backend for this workflow, extend its metadata with:

- top-1 id and score;
- top-2 id and score;
- top-1/top-2 margin;
- enrolment set version/fingerprint;
- model, VAD, dependency, and configuration identities;
- explicit `OVERLAP_OR_AMBIGUOUS` and `UNKNOWN` results.

Do not use the repository's default threshold as a calibrated VALORANT identity
boundary. Compressed team chat, Chinese/English switching, short callouts, game
effects, and simultaneous speech create domain shift. Calibrate on a held-out set
from the same capture route and preserve the human anchor plus independently
validated policy as the gate for named inference. MTSE's score alone never clears
that gate; current unvalidated results remain candidates. See the report identity
registry in [prepared-handoff.md](prepared-handoff.md).

## Distribution boundary

The repository code is MIT, but included backends and downloaded model weights keep
their own licenses. In particular, the TitaNet model card lists CC-BY-4.0. Preserve
the required attribution in any redistributed package and verify dependency/model
terms at packaging time.
