# Local media runtime contract

## Boundary

The media layer is local-first and source-read-only. It may read a source MKV,
decode frames into ignored derivatives under `work/vod-runs/<source-id>/`, and
hash those derivatives. It must never move, rename, remux, repair, truncate,
overwrite, delete, or upload the source. It does not download or install tools.

Treat all source paths as data. Every subprocess is launched with an argument
array and `shell=False`, so spaces and Unicode remain one path argument.

## Runtime discovery and release truth

`scripts/capability_gate.py` uses this exact order for both required FFmpeg
binaries:

1. explicit `--ffmpeg` / `--ffprobe` path;
2. executable found below the project `.tools` directory;
3. executable found below `FFMPEG_HOME`;
4. executable found through `PATH`.

`mkvmerge` is optional and follows explicit path, project `.tools`, then `PATH`.
It can rescue container/track metadata, but it cannot replace FFmpeg or ffprobe
for indexing and evidence extraction. Missing or unusable FFmpeg/ffprobe yields
`HOLD_MEDIA_RUNTIME`, even when `mkvmerge -J` succeeds.

The capability gate runs version-only commands. Its `PASS` proves executable
availability, not the release level `MEDIA_RUNTIME_READY`. Keep
`timing_calibration: NOT_ASSESSED` until the acceptance protocol's CFR/VFR,
actual-PTS, frame-count, window-boundary, and A/V-sync fixtures pass.

No script may fetch a binary, invoke a package manager, rewrite `PATH`, or fall
back to a cloud media service.

## Stage 0: capability report

```powershell
python .agents\skills\valorant-vod-coach\scripts\capability_gate.py `
  --project-root . `
  --output work\vod-runs\runtime-capability.json
```

The result records the selected path and discovery source for each tool, every
failed attempt, the no-download policy, and one overall status. Required tools
must both be `PASS` before extraction.

## Stage 1: read-only source probe

```powershell
python .agents\skills\valorant-vod-coach\scripts\probe_media.py `
  --project-root . `
  --source 'C:\Users\name\Videos\match capture.mkv' `
  --output-dir 'work\vod-runs\vod-example'
```

The output directory must remain below the project's `work/vod-runs` root.
The probe emits:

- `source-manifest.json` (`valorant-vod-source-manifest.v1`): stable source id,
  absolute path, size/mtime identity, optional SHA-256, normalized container
  timing, track counts, runtime status, and explicit no-decode/no-upload flags.
- `track-map.json` (`valorant-vod-track-map.v1`): every technical stream and an
  unresolved semantic-role field.
- `capability-report.json`: executable gate plus metadata backend attempts.

SHA-256 is opt-in with `--sha256`, because a full read of an 18 GB capture is
expensive. The source is opened only as `rb`; size, mtime, device, and inode are
checked before and after probing.

Technical metadata can be `PASS` while the overall run remains
`HOLD_MEDIA_RUNTIME`. Do not collapse those two facts. A single audio stream is
always `semantic_role.status: UNVERIFIED`; a title such as “Game + voice” does
not identify a speaker or prove which calls the player heard.

## Generation identity for all visual producers

New coarse, native and dense ledgers include `producer_identity` with schema
`valorant-media-producer-identity.v1`. The shared `media_provenance.py` helper
records the source stat and canonical manifest/track-map identity, generating
script and helper hashes, selected FFmpeg/ffprobe executable paths and version
lines, executable size/mtime, and the actual extraction configuration. An
overall canonical JSON digest binds the identity fields. Native and coarse
producers record the absolute stream index corresponding to their existing
`0:v:0` selector. The source, code and executable identities are checked again
before publication, without hashing the source VOD or launching extra tools.

These stamps describe new generation only. Do not attach current stamps to
historical unstamped ledgers. The shared analysis runtime rejects unstamped
evidence by default; its explicit legacy-import mode retains unavailable
generation provenance and permits only `UNVERIFIED` dependent claims. Reuse of
stamped output must still check source, code, tools, configuration and artifact
hashes. A valid stamp does not establish interpretation or coaching quality.

## Stage 2: one-second navigation index

This stage belongs to Agent B when consuming player-prepared inputs. Preparation
A does not require a full video index or live/replay alignment before submission.

```powershell
python .agents\skills\valorant-vod-coach\scripts\build_coarse_index.py `
  --project-root . `
  --source-manifest 'work\vod-runs\vod-example\source-manifest.json' `
  --output-dir 'work\vod-runs\vod-example'
```

The index selects approximately one native source frame per second in one local
FFmpeg pass, resizes it to a JPEG navigation node, parses the actual selected PTS
from FFmpeg `showinfo`, and hashes the derivative. It emits
`coarse-index.jsonl` plus `coarse-frames/` only after frame/PTS counts match,
PTS are strictly increasing, and the source identity is unchanged.

The producer also reads `track-map.json` beside the source manifest to record the
actual first video stream. Use `--track-map` when that accepted map lives
elsewhere. This does not change the navigation sampling algorithm.

Every row is `evidence_scope: LOCATOR_ONLY`. The JPEG is useful for finding a
round, death, score change, or candidate window. It is not valid evidence for
moving while firing, first-shot order, counter-strafe timing, target switching,
or any other sub-second conclusion. The requested one-second time is a locator;
the separately recorded `actual_pts_ms` is the observed source frame timestamp.

## Ordinary 4/8 FPS causal windows

`scripts/extract_dense_evidence.py` is the shared local extractor for manually
started Agents and optional API harnesses. It selects one real source frame per
half-open 250 ms (4 FPS) or 125 ms (8 FPS) bucket, anchored at each requested
window start. It never duplicates or interpolates frames to fill a missing
bucket. Each window may be up to 180 seconds; one invocation is limited to 12
events, 600 seconds total and 4800 requested frames. A smaller explicit
`max_frames` budget is enforced before decoding. Exceeding any limit is a HOLD;
the extractor never reduces sampling or truncates a causal window silently.

Create a request under the ignored run directory:

```json
{
  "schema_version": "valorant-vod-dense-evidence-request.v1",
  "source_id": "vod-example",
  "video_stream_index": 0,
  "sampling_fps": 4,
  "include_audio": false,
  "max_frames": 120,
  "max_width": 1280,
  "image_format": "jpeg",
  "jpeg_quality": 2,
  "events": [{
    "event_id": "R07-causal-phase",
    "round_id": "R07",
    "window_start_ms": 397000,
    "window_end_ms": 427000,
    "reason": "inspect initiating information, contact and causal continuation"
  }]
}
```

Run it with the same explicit runtime arguments as other media commands:

```powershell
python .agents\skills\valorant-vod-coach\scripts\extract_dense_evidence.py `
  --project-root . `
  --source-manifest 'work\vod-runs\vod-example\source-manifest.json' `
  --track-map 'work\vod-runs\vod-example\track-map.json' `
  --request 'work\vod-runs\vod-example\dense-request.json' `
  --output-dir 'work\vod-runs\vod-example\causal-01'
```

`video_stream_index` is the absolute ffprobe stream index, never an inferred
default track. The accepted source manifest and complete ffprobe track map are
required. Input seeking uses elapsed source time while `-copyts` preserves the
container PTS origin, including nonzero starts. Independent ffprobe decoding
enumerates actual integer frame PTS in the requested window; a rational reference
selector and FFmpeg's own PTS selector must agree exactly, with no missing
sampling bucket, before evidence can be published. Both decoders are bounded to
the requested interval plus a short seek/reorder margin and a per-process timeout.

Successful output is `dense-event-windows.jsonl` using the existing
`valorant-vod-evidence-window.v1` row shape, plus
`evidence-dense/<event-id>/frame-*.jpg` (or PNG). Rows include explicit stream,
source fingerprint, source origin, request/track-map/manifest/script/helper/tool
identities, sampling policy and independent coverage result. Each asset records
an evidence ID, SHA-256, actual integer PTS with time base, actual source
milliseconds, requested bucket time, source/output dimensions and encoding.
Defaults are JPEG quality 2 and width at most 1280, without upscaling. Set
`max_width: null` to retain source dimensions, and `image_format: "png"` to avoid
JPEG loss. Resizing and lossy encoding remain explicit evidence limitations;
4/8 FPS causal frames never become native-frame mechanics evidence.

The source stays outside the project and its size, mtime, device and inode must
match the manifest before and after decoding. Outputs publish exclusively;
existing outputs or locks return `HOLD_OUTPUT_EXISTS`. There is no automatic
cache reuse: consumers must verify the recorded extraction fingerprint and
asset hashes before reusing old evidence. A failed window prevents publication
of the whole requested ledger. Audio remains separately prepared and
`include_audio: true` returns `HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED`.

Synthetic CFR, VFR, reordered-frame, nonzero-origin and explicit second-stream
checks live in `tests/test_dense_evidence.py`. They establish mechanical sampling
behavior only, not gameplay quality or corpus acceptance. Use the native
extractor below for decisive sub-second ordering; do not shorten a longer causal
phase merely to fit its five-second mechanics limit.

## Stage 3: actual-PTS native visual evidence

Create an explicit request; discovery heuristics must not silently turn into
evidence:

```json
{
  "schema_version": "valorant-vod-evidence-request.v1",
  "source_id": "vod-example",
  "include_audio": false,
  "events": [
    {
      "event_id": "R07-first-contact",
      "round_id": "R07",
      "window_start_ms": 412500,
      "window_end_ms": 414500,
      "reason": "verify visible motion and first-shot ordering"
    }
  ]
}
```

Then run:

```powershell
python .agents\skills\valorant-vod-coach\scripts\extract_evidence.py `
  --project-root . `
  --source-manifest 'work\vod-runs\vod-example\source-manifest.json' `
  --track-map 'work\vod-runs\vod-example\track-map.json' `
  --request 'work\vod-runs\vod-example\evidence-request.json' `
  --output-dir 'work\vod-runs\vod-example'
```

The v1 extractor attempts to select native source frames inside each requested
window, preserves native dimensions, disables interpolation, records actual PTS
from FFmpeg `showinfo`, validates PNG dimensions against the mapped video track,
and hashes each frame. It may report `PASS` only when an independent ffprobe
`-show_frames` reference agrees with the extracted PTS sequence. The coverage
gate checks first/last boundary error, maximum PTS gap, expected minimum frame
count, and exact reference/extraction frame count with a one-millisecond PTS
tolerance. CFR-like input is checked against both nominal FPS and reference PTS;
VFR input uses its actual reference cadence and fails closed when that cadence
is too sparse to establish continuity. A one-second 60 FPS window containing
only two frames is always `HOLD_NATIVE_EVIDENCE_EXTRACTION`, even if both tools
return the same two timestamps.

The independent ffprobe PTS reference reads a bounded one-second decoder tail
to include reordered B-frames, then filters back to the exact requested window.
That extra read does not expand the registered evidence or native-frame budget.
An unresolved sequence mismatch remains HOLD; the margin is not proof of coverage.

Native windows use the same half-open `[start_ms, end_ms)` interval as evidence
packets: the frame exactly at the end belongs to the next window. FFmpeg `trim`
preserves input timestamps and excludes that endpoint; input `-t` also bounds
reading to the requested window plus the seek lookback. Input `-ss` is computed
relative to the recorded container origin, while filtering and `showinfo` stay
in the absolute PTS domain. The one-millisecond reference matching tolerance
does not authorize publishing a frame outside the requested interval. See the
[FFmpeg trim contract](https://ffmpeg.org/ffmpeg-filters.html#trim) and
[input duration options](https://ffmpeg.org/ffmpeg.html#Main-options).

If ffprobe cannot establish a reliable frame-PTS reference, the extractor writes
no ledger or evidence. Final paths are published exclusively: existing evidence
is never replaced. The source must remain outside the project repository, while
all derivatives remain under `work/vod-runs`. A run is bounded to 12 events, 5
seconds per event, and 30 seconds total native-frame duration. Successful output
is `event-windows.jsonl` plus `evidence-native/<event-id>/`; it means coverage was
verified against the independent reference, not an unchecked promise that every
possible source frame was decoded.

Audio extraction is intentionally not implemented in this legacy v1 extractor. `include_audio: true`
returns `HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED` and writes no evidence. This prevents
an uncalibrated clip boundary or single mixed stream from being presented as
speaker-attributed communication evidence.

## Separate local preparation audio path

`valorant_prep.speech.prepare_audio` runs outside the native visual extractor.
Its explicit selected source/stream inputs and local model configuration produce
an audio manifest, source-timed segments and stage gaps under the ignored run.
Inspect actual capability results: missing local models/backends, extraction,
timing or transcription failures must persist as precise WITH_GAPS stage records.
Do not describe installation, metadata or a successful handoff hash check as real
audio readiness. The legacy extractor's HOLD is not removed by this interface.

Keep multichannel PCM and model input timing separate. WAV sample zero is not
necessarily video source zero; retain sample-to-source-PTS segments, stream index,
gaps, extraction/tool/model identities and hashes. Resuming must verify those
identities before reusing each derivative. Do not reuse old interpretations after
policy/model changes or attach the latest labels to stale audio snapshots.

Read [prepared-handoff.md](prepared-handoff.md) for frozen handoff validation and
[speaker-confirmation.md](speaker-confirmation.md) for human anchors, optional
matching, overlap/game-voice rejection and independent policy acceptance. Audio
source timing provides same-source replay only; it does not establish paired
event alignment. Actual full navigation, dual clocks and causal windows stay in B.

## Fail-closed statuses

| Status | Meaning | Evidence written |
| --- | --- | --- |
| `PASS` | This mechanical stage completed and verified its own invariants. | Only the documented artifact type |
| `HOLD_MEDIA_RUNTIME` | FFmpeg or ffprobe is missing/unusable. | No index or evidence |
| `HOLD_MEDIA_PROBE` | No metadata backend produced usable technical metadata. | Status manifests only |
| `HOLD_COARSE_INDEX_*` | Input, frame/PTS alignment, or extraction failed. | No locator index |
| `HOLD_EVIDENCE_REQUEST` | Request/source/track identity or bounds are invalid. | No evidence |
| `HOLD_NATIVE_EVIDENCE_EXTRACTION` | Native dimensions, PTS coverage/boundaries/gaps, frame count, independent reference, or extraction failed. | No evidence |
| `HOLD_DENSE_EVIDENCE_EXTRACTION` | Dense sampling buckets, exact reference PTS, dimensions, source integrity, or extraction failed. | No dense ledger or evidence |
| `HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED` | Audio was requested before calibrated support exists. | No evidence |
| `HOLD_OUTPUT_EXISTS` | A prior derivative would be overwritten. | Existing data left untouched |

A structured HOLD is a successful safety outcome, not a reason to create empty
files, placeholder JSONL rows, screenshots, or inferred timestamps. Never call a
coarse locator a native evidence window, and never turn one event into a repeated
pattern claim.
