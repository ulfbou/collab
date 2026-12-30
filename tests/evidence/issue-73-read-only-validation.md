# Issue #73 read-only validation pilot

**Status:** partial technical evidence; model success not established  
**Authority:** [Issue #73](https://github.com/ulfbou/collab/issues/73), current repository contracts and tests  
**Evidence class:** non-authoritative projection. This record does not observe state, authorize change, accept results, or advance workflow state.

## Result

The existing components exercise the established identity and read-only contracts, but the required end-to-end continuation cannot be recovered or presented from one designated artifact. No product implementation or schema change was made: the smallest safe next step depends on clarifying the continuation artifact/projection boundary, not on introducing new semantic identities.

- **Implementation result:** existing focused components pass; no integrated `VALIDATE_CANDIDATE` execution path was found in the repository.
- **Model result:** not established. The pilot cannot demonstrate restart continuation or an operator-readable lawful next action without reconstructing the chain from separate artifacts and test inputs.
- **Semantic result:** provisional semantics were exercised, not declared Stable. Existing identity dimensions were sufficient in the tests; no generic semantic-version field or new lineage subsystem is justified by the evidence.
- **Recovery result:** accepted-publication atomicity is exercised. Recovery of a partially completed validation boundary from a persisted continuation artifact is not.
- **Mutation result:** no candidate edit, hosted mutation, issue/PR mutation, integration, synchronization, or cleanup was performed.

## Falsification Log

| Ref | Requirement | Preserved evidence and contracts | Observation | Smallest proposed resolution | Outcome |
|---|---|---|---|---|---|
| F-73-1 | Execute the read-only slice from observations through acceptance and publication as one traceable validation. | `collab/observations.py`; `collab/development_intent.py`; `collab/obligation_normalization.py`; `collab/continuation_classification.py`; `collab/preparation_planning.py`; `collab/preparation_materialization.py`; `collab/result_acceptance.py`; `collab/accepted_transition_publication.py`; their focused tests. | The repository contains these independently callable stages, but no production composition for the named `VALIDATE_CANDIDATE` workflow was found. Component tests do not establish that one controlling identity chain survives across all stages. | Add a focused, read-only composition test using the current contracts before claiming end-to-end implementation success. Do not add a general runtime. | add |
| F-73-2 | Resume from a designated continuation artifact without chat-history reconstruction. | `collab/boundary_attempts.py` serializes one attempt; `collab/preparation_materialization.py` emits a package manifest; `collab/accepted_transition_publication.py` resolves accepted publication state. | These are separate records. The package manifest does not contain completed/failed operations, acceptance state, or lawful next action; the attempt serializer does not bind the package, live observation, acceptance, and publication into a recovery entry point. | Specify the designated artifact and its existing identity references, then exercise restart recovery. Add only references whose absence is demonstrated; do not infer new identity dimensions. | revise |
| F-73-3 | A person without the preceding chat can identify the permitted next action, prerequisites, and required return evidence. | Preparation output is rendered by `materialize_preparation_plan`; the classifier returns `decision`, `blockedOperations`, `missingDomains`, applicability, and diagnostics; acceptance returns `lawfulContinuation`. | No operator-facing projection joining those structured outputs was found. The preparation prompt is produced before continuation and is not a projection of the post-attempt/acceptance state. | Add a bounded read-only projection over the existing structured records, and compare it with those records in a focused test. It must not infer authority or change lifecycle semantics. | add |
| F-73-4 | Exercise the current identity dimensions before introducing another identity or lineage field. | `tests/test_observations.py`; `tests/test_development_intent.py`; `tests/test_obligation_normalization.py`; `tests/test_continuation_classification.py`; `tests/test_result_acceptance.py`; `tests/test_accepted_transition_publication.py`. | Tests cover capture-versus-state identity, AuthoritySet content changes, receipt applicability invalidation, controlling identity changes, acceptance applicability, and publication replay. No concrete ambiguity requiring a generic semantic-version field or new lineage subsystem was reproduced. | Continue using the existing declared identities and preserve older evidence under its declared contracts. | reject |

## Provisional Semantics Registry

Statuses below are limited to the Issue #73 vocabulary. `Exercised` is not a claim of stability.

| Semantic unit / controlling identity | Status | Supporting evidence | Dependencies | Hardening blocker / revision reference |
|---|---|---|---|---|
| Current State capture, `captureId`, `stateIdentityNormalizationVersion` | Exercised | `tests/collab-current-state-tests.sh`: distinct captures can share semantic identity; material state changes alter it; mutation sentinel remains clear. | #61, #62 | Capture identity is not a restart/recovery ledger. F-73-2. |
| Development Intent and AuthoritySet | Exercised | `tests/test_development_intent.py`: issue content and authority content affect their established identities; conflicts and missing declarations remain explicit. | #63 | No broader conclusion about the complete pilot chain. |
| Normalized obligations and Boundary/Receipt applicability | Exercised | `tests/test_obligation_normalization.py`; `tests/test_continuation_classification.py`; `tests/test_boundary_attempts.py`. | #64, #65, #69 | Existing receipts are applicability-bound; continuation-chain persistence remains unproved. F-73-2. |
| Preparation selection and materialization | Exercised | `tests/test_preparation_planning.py`; `tests/test_preparation_materialization.py`, including `STATE_ONLY` and `FOCUSED`. | #66, #67 | Generated preparation output is not the required post-continuation projection. F-73-3. |
| Continuation classification and partial-attempt recording | Exercised | `tests/test_continuation_classification.py`; `tests/test_boundary_attempts.py`, including stale receipt rejection and bounded resume operation. | #68, #69 | Pure classification/serialization is not a designated persisted recovery artifact. F-73-2. |
| Collaboration Result, Result Acceptance, and accepted publication | Exercised | `tests/test_collaboration_results.py`; `tests/test_result_acceptance.py`; `tests/test_accepted_transition_publication.py`. | #70, #71, #72 | Acceptance/publication cases pass, but their composition with observation, preparation, and continuation is not established by those unit tests. F-73-1. |

No unit is marked `Stable`. The Current State schema includes the publisher's `publication` field; this pilot found no schema mismatch there.

## Recovery Log

### R-73-1: injected accepted-publication replacement failure

- **Trigger and interruption:** injected `OSError` at stable `CURRENT` replacement, after the immutable publication unit was materialized.
- **Persisted artifacts:** in bootstrap, the complete immutable unit may remain while `CURRENT` remains absent; with an existing authority, the prior `CURRENT` bytes remain unchanged.
- **Expected fidelity:** failed replacement must not advance authoritative state; a later restart must identify the prior accepted state exactly.
- **Observed fidelity:** `test_actual_stable_replace_failure_preserves_prior_reference` verifies the bootstrap reference remains absent while a unit exists. `test_existing_authority_is_byte_identical_on_replacement_failure` verifies the prior reference is byte-identical. These prove atomic publication safety, not recovery of a partial validation attempt.
- **Recovery steps / elapsed time:** no test performs restart recovery after this failure. A three-test publication check (the two failure tests plus `test_fresh_process_end_to_end_publication_is_deterministic`) took **3.47 seconds total**; this is command wall time, not per-recovery time. The fresh-process test republishes deterministically; it does not resume a prior attempt.
- **Manual interventions / legacy assistance:** none in the automated checks; no legacy continuation assistance was exercised.
- **Preserved decisions and acceptance evidence:** the prior `CURRENT` authority is preserved; the tests do not recover completed operations, a lawful next action, or a full continuation chain.
- **Boundary and applicable observation:** publication tests bind the accepted boundary and prior state identity. Inputs are synthetic test fixtures, not a live Issue #73 observation; `captureId` is preserved by publication and resulting state identity changes through accepted publication.
- **Outcome:** publication failure atomicity exercised; continuation recovery fidelity unresolved. F-73-2.

### Restart comparison baseline declared before measurement

The comparison baseline is a cold restart with no persisted continuation artifact: reconstruct the same boundary, controlling identities, completed operations, and acceptance state from prior conversation plus repository evidence. No comparative timing was taken because the required persisted continuation artifact was not found. The 3.47-second test-command wall time above must not be interpreted as a recovery-time comparison.

## Validation evidence and limitations

- `bash tests/collab-current-state-tests.sh` — passed.
- Focused component run — **201 passed, 3 deselected, 28 subtests passed**. The three deselected publication cases require Windows symlink creation; the environment returned `WinError 1314` (symlink privilege unavailable).
- Initial broader focused run — **257 passed, 3 failed** only while attempting those same unsupported symlink creations. This is an environment limitation, not evidence that the symlink-rejection behavior passed.
- The executed tests exercise the listed contracts individually. They do not establish the missing cross-stage continuation artifact or operator projection.

## Bounded follow-up authority

Before claiming Issue #73 model success, authorize or define only the minimal read-only composition that (1) names the continuation artifact using existing identities, (2) supports restart resolution of completed/partial work and acceptance state, and (3) renders the structured lawful next action, prerequisites, and return evidence. Do not add a generic semantic-version field, new lineage subsystem, candidate mutation, or hosted mutation as part of that follow-up.
