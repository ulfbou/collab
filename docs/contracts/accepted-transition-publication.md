# Accepted transition publication

Issue #71 decides whether a `ResultAcceptance` is eligible. Issue #72 does not change that policy; it validates the unmodified decision, binds every controlling identity, accepted receipt, and accepted artifact, and publishes one accepted transition.

`CURRENT` is the only stable authority. It contains an immutable unit identity. Readers reject symlinks, missing or malformed manifests, absent constituents, size/hash/schema failures, and manifest-to-constituent identity mismatches. Immediately before replacing `CURRENT`, publication re-resolves it and requires its durable CurrentState identity to equal the supplied prior identity.

A unit contains the acceptance decision, accepted transition, next CurrentState, receipt ledger, accepted receipts, accepted artifacts, and a manifest. The next state is constructed field by field from the validated prior state. Existing observations, relationships, controlling and working state, candidate, classifications, verification, completeness, consistency, limitations, history, and unrelated evidence are preserved; the new history entry and satisfied obligations come from the accepted decision.

A missing `CURRENT` requires explicit bootstrap authorization. Exact authoritative replay returns `already-complete`; a complete preexisting unit can be committed after prior-state verification. Stale and conflicting replay are rejected. Corrupt units are never complete. Materialization precedes the single atomic replacement of `CURRENT`; replacement failure leaves the prior reference authoritative and may retain the complete unreferenced unit as truthful attempt evidence.

Publication performs no candidate, Git, hosted, synchronization, integration, cleanup, or network mutation.

## Semantic identity and portable unit key

The publication unit has three deliberately separate representations:

- `unitId` is the canonical domain identity `sha256:publication:v1:<64-lowercase-hex-digest>` and remains in the verified manifest.
- `unitKey` is exactly the validated 64-character lowercase hexadecimal digest extracted from `unitId`. Callers cannot supply it independently.
- `CURRENT` contains only `unitKey` followed by one newline.

The implementation validates the complete semantic identity before deriving the key. It never performs generic character replacement. On resolution it validates `CURRENT` against the exact portable grammar, opens only the corresponding direct child of the verified `units` directory, validates the manifest, derives the expected key from the manifest's canonical identity, and requires exact equality. A directory-key/manifest-identity mismatch is corruption.

Both final and `.partial` names are derived solely from the validated key. They therefore contain no colon, separator, control character, trailing dot or space, Windows device name, locale-dependent material, or process-dependent material. Immutable materialization completes and verifies every constituent before the single atomic `CURRENT` replacement.

## Exact reference, immutable evidence, and protected paths

The supplied publication-root path is rejected if the lexical path is a symlink before any resolution or write. The units root, selected unit, manifest, and every constituent remain protected by symlink rejection. `CURRENT` is parsed as exact bytes: one 64-character lowercase hexadecimal unit key, optionally followed by exactly one LF byte. No leading or trailing whitespace, CRLF, additional line, tab, control, or normalization is accepted.

Non-empty receipts and artifacts are authorized only by the unchanged Issue #71 `ResultAcceptance`. Supplied immutable bytes must reconcile exactly with accepted IDs and match the accepted `details` byte size and SHA-256. Missing, additional, or altered material rejects. Because the current Issue #71 contract exposes no receipt-invalidation authority, publication rejects every requested invalidation rather than allowing caller input to create authority. The manifest binds each immutable receipt and artifact constituent by path, size, and SHA-256, while CurrentState records the exact accepted identifier ledger.

Publication preserves protected CurrentState fields by explicit field construction, appends one acceptance-derived history transition, recomputes state identity after complete construction, materializes and verifies the immutable unit, and changes authority exactly once through stable `CURRENT` replacement. Runtime publication performs no Git, hosted, network, integration, merge, synchronization, or cleanup operation.
