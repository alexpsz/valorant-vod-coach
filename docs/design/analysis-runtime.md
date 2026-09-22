# Shared analysis runtime

Design revision: `shared-analysis-runtime.v1`.

The primary product workflow remains local preparation followed by a prompt pasted
into an external assistant with local file, command and image-reading tools. The
optional API case experiment uses the same frozen preparation, media extraction
and evidence contracts. A subscription assistant is not assumed to expose an API.

## One factual contract, different execution hosts

The copied prompt explicitly names the repository instructions and Skill. It must
work without vendor-specific automatic discovery of AGENTS.md or Skills. Codex,
Antigravity and Claude Code are host labels, not proof of file, visual, audio or
command capabilities. The actual host must inspect its tools and preserve a HOLD
or scoped gap for unavailable capabilities. A text-only shell result is not image
inspection. A transcript is not a listened audio window.

All hosts use checked-in 1 FPS navigation, 4/8 FPS causal-window extraction and
bounded native-frame tools. An executable helper's PASS establishes that helper's
mechanical invariants only. Models still inspect the actual images and assess
decisions, alternatives and training. Cross-host consistency means agreement on
source identity, observed facts, time references, information boundaries, unknowns
and material reasoning, not byte-identical prose or guaranteed identical answers.

## Frozen preparation and independent execution

Keep `player-assisted-review.v1.1` unchanged. An analysis run references the exact
validated handoff and its SHA-256; it never changes the handoff's historical
MANUAL_AGENT_HANDOFF / NOT_STARTED fields. A new execution manifest records the
explicitly started mode, selected scope and runtime/analysis-rule identity. API
transmission requires separate, bounded consent for the exact provider and payload.
Neither creating a run nor choosing a provider authorizes media transmission.

Prepared POV and replay sources keep separate clocks. Registering metadata is
allowed before interpretation; exposing replay frames requires a frozen POV
assessment, or a disclosed prior-exposure record. The program can enforce ordering
through its own tools, but cannot certify what a person or outside assistant saw
elsewhere. It never labels that historical exposure as a blind assessment.

Evidence packets bind source/stream/window, actual PTS, image hashes, sampling
scope and known gaps. Claims cite existing evidence. Sparse or dense frames cannot
establish native-frame firing/stop ordering. Unknown speaker identities and
unvalidated inferred voice matches remain unavailable for named blame.

## API scope

The first API workflow is an explicitly selected, bounded POV case experiment.
It does not silently satisfy a request for a complete paired review. The user
selects a local provider profile, prepares a case locally, inspects the frame count
and transfer scope, and explicitly starts the API request. The initial route sends
images and selected match declarations, not source video, raw sound, transcripts,
voice references, local paths or the private project memory. It therefore cannot
establish audio-dependent conclusions.

Provider declarations, synthetic protocol probes and game-specific quality
evaluation are separate records. No shipped model is claimed gameplay-qualified.
API output remains experimental, even if its schema and model review pass. Model
review, human review and export QA are distinct. No silent model/provider fallback,
unbounded retries or automatic re-send after an uncertain paid request is allowed.

## Public and local files

The existing `.gitignore` stays unchanged. Public files are implementation, rules,
schemas, examples without keys and non-private tests. Provider profiles live in
`config/analysis.local.json`; credentials are referenced through environment
variable names. The browser never receives their values. Evidence, API payload
fingerprints, replies and reports stay under ignored `work/vod-runs/`.

Validation uses synthetic media and fake provider transports without sending user
recordings or using a paid service. Those tests do not establish real match quality
or equivalent outputs across commercial harnesses.
