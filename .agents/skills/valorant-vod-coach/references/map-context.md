# Map-specific tactical context

## Map is a required analytical variable

With a validated prepared handoff, begin with the user's declared map, roster and
stable team identities. Retain `USER_DECLARED` provenance and check relevant visual
consistency using the HUD procedure below; do not require repeat form entry or
pretend the declaration was visually OBSERVED. Preserve discrepancies for focused
correction. Initial match side, first/second half side and each recording's start
phase/side are distinct declarations. Teams/IDs do not swap on side change, and
overtime/mid-match recording must not inherit a guessed standard side sequence.

Do not evaluate a team execute, rotation, hold, retake, or post-plant independently
of the selected map. Identify the map from the persistent top-left HUD minimap, not
from environmental art, architecture, or world-scene geometry.

Use this procedure:

1. crop the top-left minimap from multiple buy and live-play timestamps in the
   first-person recording;
2. do the same independently for a paired replay when present;
3. read visible A/B/C site letters, count sites, trace route connectivity, and match
   the complete outline against a known map template;
4. normalize minimap rotation before matching; do not mirror the topology unless
   the capture settings prove that the HUD is mirrored;
5. require one unique template to agree across at least two clear samples, and
   across both recordings when both are available;
6. record the matched localized/canonical name, samples, template identity, and
   confidence; use the user's correction as `MANUAL_USER_CONFIRMATION`;
7. cross-check current map mechanics or names against an official source only when
   they affect the report.

The minimap is present throughout ordinary first-person footage as well as replay,
so map identification does not depend on aligning the two video clocks. If the HUD
is cropped, obscured, too small, or no unique template matches, set the map to
`UNVERIFIED` and ask the user. Never substitute scene-geometry recognition.

## Build a match-local map model

Use three distinct knowledge layers. Store the supporting records in the internal
analysis described by [coaching-analysis.md](coaching-analysis.md); the player
report explains only the map relationships that change the reviewed decision.

1. **Map structure and mechanics.** Establish the localized/canonical map and
   callout names, sites, main lanes, connectors, contested junctions, plant areas,
   support routes, elevation, and any changeable geometry. Verify unfamiliar or
   changeable mechanics against an official primary source when they affect a
   recommendation. Keep source URL, access date, described revision, and
   applicability to the VOD. A current source is not proof of an older map state;
   mark unresolved version applicability explicitly.
2. **The round's actual state.** From the supplied VODs record which relevant
   paths are open, which sight lines are cut by utility or walls, which areas have
   an evidenced owner, and which teammates can support the next contact. Record
   meaningful state changes with source-local times. On a map with falling,
   destructible, or otherwise changing walls, assess the relevant wall state
   before relying on that route or sight line. A static map outline cannot prove
   a route was available at the decision time. If this state could reverse a main
   recommendation, request a bounded evidence follow-up through the workflow;
   do not simply reuse a static explanation with a blanket unknown-state note.
3. **Optional match examples.** Use professional play only when a specific match,
   round, map revision, composition, and utility sequence illustrate the same
   constraint. Identify what can be simplified for this team and what cannot be
   transferred. Such examples explain an alternative; they do not prove what
   happened or what this player knew in the user's VOD. They are optional and
   never a prerequisite for an otherwise supported local review.

Reading public official map or mechanic information uses no source media. Its
research authorization is separate from authorization to upload or transcribe a
user VOD. Follow the user's internet-research scope, and never treat permission
to read a public page as permission to send media, transcripts, or private
identities to a service. Do not download tools or models as part of a map lookup.

## Map-conditioned judgments

Translate generic concepts into local geometry:

- “spacing” becomes the exact choke, connector, cover pair, and reachable trade line;
- “map control” names the lane or rotation junction whose loss changes defender
  uncertainty or attacker options;
- “fast/slow rotation” is relative to this map's routes and the information time;
- “good plant” is evaluated against the surviving team locations, available
  utility, and specific retake paths;
- “utility value” is whether it blocks or clears the map's decisive sight line long
  enough for the next team action;
- “default setup” is a hypothesis supported by repeated rounds, never a universal
  meta claim.

Compare attack and defense separately. Three-site maps, teleport/door maps, long
rotation maps, and vertically layered maps create different information and
coverage obligations. A recommendation must name the relevant local feature and
state why it changes the tradeoff.

Test the explanation by substituting another map name: if its reasoning survives
unchanged, it is probably a general team principle and should be presented as
such. A map-specific claim must depend on the actual route, changing state,
utility interaction, or objective geometry. For a tactical board, show the
relevant positions, blocked lines, and feasible alternative route when evidence
supports them. A minimap identity board alone does not explain the tactic.

## Correction and invalidation

Store map identity with an evidence state such as `MINIMAP_TEMPLATE_MATCH`,
`MANUAL_USER_CONFIRMATION`, `OFFICIAL_CROSSCHECKED`, or `UNVERIFIED`. A match must
retain its minimap sample ids and template id. Environmental geometry is not an
allowed map-identity evidence state.

If the user or stronger evidence corrects the map:

1. invalidate every conclusion that depends on the old map identity, including site
   count, named routes, rotation logic, and map-specific protocols;
2. retain source-local observations that remain visible without the old name;
3. rebuild the map model and re-evaluate dependent claims;
4. record the correction and superseded report hash in the catalog or report;
5. do not merely replace the title.

## Knowledge freshness

The VOD is authoritative for what happened. Agent/map names, callouts, geometry,
and balance behavior that may have changed are `UNVERIFIED_CURRENT` until checked
against an official source. Current meta popularity is never required to explain
visible geometry and must not be presented from memory as fact.
