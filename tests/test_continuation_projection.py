import copy
import hashlib
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from collab.continuation_projection import (
    load_continuation_projection,
    persist_continuation_projection,
    project_continuation,
    serialize_continuation_projection,
)


ROOT = Path(__file__).resolve().parents[1]


def boundary():
    return {"boundaryId": "sha256:boundary:v1:" + "1" * 64, "status": "pending"}


def attempt(status="NOT_ATTEMPTED"):
    return {
        "attemptId": "sha256:boundary-attempt:v1:" + "2" * 64,
        "operationPlanIdentity": "sha256:operation-plan:v1:" + "3" * 64,
        "operations": [
            {"operationId": "prepare", "ordinal": 0, "status": "COMPLETED"},
            {"operationId": "validate", "ordinal": 1, "status": status,
             **({"failure": {"code": "VALIDATION_FAILED", "owner": "WORKFLOW"}} if status == "FAILED" else {})},
            {"operationId": "publish", "ordinal": 2, "status": "NOT_ATTEMPTED"},
        ],
        "resumeOperationId": "validate",
        "automaticContinuationAllowed": True,
    }


def classification(decision="RESUME_PARTIAL_BOUNDARY"):
    return {
        "classifierIdentity": "sha256:continuation:v1:" + "4" * 64,
        "decision": decision,
        "blockedOperations": [],
        "missingDomains": [],
        "applicability": {"applicable": True, "invalidators": []},
        "diagnostics": [],
    }


def acceptance(outcome="PARTIAL_EVIDENCE_RETAINED"):
    lawful = {
        "PARTIAL_EVIDENCE_RETAINED": "PARTIAL_CONTINUATION",
        "BLOCKED_EVIDENCE_RETAINED": "PARTIAL_CONTINUATION",
        "FAILED_EVIDENCE_RETAINED": "PARTIAL_CONTINUATION",
        "STALE_REJECTED": "NEW_BOUNDARY",
        "STRUCTURALLY_INVALID": "REPAIR_CANDIDATE",
        "REQUIRES_LIVE_REOBSERVATION": "LIVE_REOBSERVATION",
        "REQUIRES_CANDIDATE_REPAIR": "REPAIR_CANDIDATE",
        "ACCEPTED": "PUBLISH_TRANSITION",
    }[outcome]
    value = {
        "schema": "collab/result-acceptance/v1",
        "normalizationVersion": "1",
        "outcome": outcome,
        "transitionEligible": outcome == "ACCEPTED",
        "lawfulContinuation": lawful,
        "controllingStateId": "sha256:v1:" + "6" * 64,
        "captureId": "capture:test",
        "collaborationResultId": "sha256:collaboration-result:v1:" + "9" * 64,
        "controllingIdentities": {
            "boundary": "sha256:boundary:v1:" + "1" * 64,
            "state": "sha256:v1:" + "6" * 64,
        },
        "structuralVerification": "passed",
        "applicabilityVerification": "passed",
        "scopeVerification": "passed",
        "artifactVerification": "passed",
        "receiptVerification": "passed",
        "liveVerification": "passed",
        "acceptedClaims": [],
        "acceptedObservations": [],
        "acceptedArtifacts": [],
        "acceptedReceipts": [],
        "retainedPartialEvidence": [{"id": "evidence"}] if outcome != "ACCEPTED" else [],
        "satisfiedObligations": [] if outcome != "ACCEPTED" else ["obligation"],
        "unsatisfiedObligations": ["obligation"] if outcome != "ACCEPTED" else [],
        "limitations": [],
        "diagnostics": [],
    }
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    value["acceptanceDecisionId"] = "sha256:result-acceptance:v1:" + hashlib.sha256(canonical).hexdigest()
    return value


def test_partial_projection_exposes_completed_partial_and_resume():
    value = project_continuation(
        boundary=boundary(), attempt=attempt(),
        classification=classification(),
    )
    assert value["activeBoundary"]["boundaryId"] == boundary()["boundaryId"]
    assert value["work"]["completedOperationIds"] == ("prepare",)
    assert value["work"]["partialOperationIds"] == ("publish", "validate")
    assert value["work"]["resumeOperationId"] == "validate"
    assert value["nextLawfulAction"] == "RESUME_PARTIAL_BOUNDARY"
    assert "boundary-attempt:resumeOperationId" in value["requiredReturnEvidence"]


def test_failed_work_uses_existing_attempt_failure_and_narrow_repair():
    value = project_continuation(
        boundary=boundary(), attempt=attempt("FAILED"),
        classification=classification("REPAIR_NARROW_FAILURE"),
    )
    assert value["work"]["failedOperations"][0]["code"] == "VALIDATION_FAILED"
    assert value["nextLawfulAction"] == "REPAIR_NARROW_FAILURE"


def test_acceptance_state_matrix():
    cases = [
        ("BLOCKED_EVIDENCE_RETAINED", "PARTIAL_CONTINUATION"),
        ("FAILED_EVIDENCE_RETAINED", "PARTIAL_CONTINUATION"),
        ("STALE_REJECTED", "NEW_BOUNDARY"),
        ("STRUCTURALLY_INVALID", "REPAIR_CANDIDATE"),
        ("REQUIRES_LIVE_REOBSERVATION", "LIVE_REOBSERVATION"),
        ("REQUIRES_CANDIDATE_REPAIR", "REPAIR_CANDIDATE"),
    ]
    for outcome, action in cases:
        value = project_continuation(
            boundary=boundary(), attempt=attempt(),
            classification=classification(), acceptance=acceptance(outcome),
        )
        assert value["nextLawfulAction"] == action
        assert value["acceptance"]["outcome"] == outcome
        assert "obligation" in value["prerequisites"]


def test_accepted_publication_and_replay_are_distinct():
    accepted = acceptance("ACCEPTED")
    publication = {
        "status": "published",
        "unitId": "sha256:publication:v1:" + "7" * 64,
        "unitKey": "7" * 64,
        "resultingStateIdentity": "sha256:v1:" + "8" * 64,
        "acceptanceDecisionId": accepted["acceptanceDecisionId"],
        "priorStateIdentity": accepted["controllingStateId"],
    }
    published = project_continuation(
        boundary=boundary(), acceptance=accepted,
        publication=publication,
    )
    replay_publication = dict(publication, status="already-complete")
    replay = project_continuation(
        boundary=boundary(), acceptance=accepted,
        publication=replay_publication,
    )
    assert published["nextLawfulAction"] == "REPLAY_ALREADY_COMPLETE"
    assert replay["nextLawfulAction"] == "REPLAY_ALREADY_COMPLETE"
    assert "publication:unitId" in replay["requiredReturnEvidence"]


def test_stale_publication_and_failed_publication_actions():
    base = acceptance("ACCEPTED")
    stale = project_continuation(boundary=boundary(), acceptance=base,
                                 publication={"status": "stale"})
    failed = project_continuation(boundary=boundary(), acceptance=base,
                                  publication={"status": "failed"})
    assert stale["nextLawfulAction"] == "REOBSERVE_STATE"
    assert failed["nextLawfulAction"] == "REPAIR_PUBLICATION"
    assert "live-evidence:reobservation" in stale["requiredReturnEvidence"]


def test_fresh_process_and_fresh_projection_are_deterministic():
    before = copy.deepcopy({
        "boundary": boundary(),
        "attempt": attempt(),
        "classification": classification(),
        "acceptance": acceptance(),
    })
    first = project_continuation(**before)
    second = project_continuation(**copy.deepcopy(before))
    assert first == second
    assert before == {
        "boundary": boundary(),
        "attempt": attempt(),
        "classification": classification(),
        "acceptance": acceptance(),
    }
    code = (
        "from collab.continuation_projection import project_continuation\n"
        "print(project_continuation(boundary={'boundaryId':'sha256:boundary:v1:'+'1'*64,'status':'pending'}))"
    )
    env = dict(__import__("os").environ)
    env["PYTHONPATH"] = str(ROOT)
    outputs = [
        subprocess.check_output([sys.executable, "-c", code], text=True, env=env).strip()
        for _ in range(2)
    ]
    assert outputs[0] == outputs[1]
    assert serialize_continuation_projection(first) == serialize_continuation_projection(second)


def test_projection_is_immutable_and_rejects_wrong_record_types():
    value = project_continuation(boundary=boundary())
    with pytest.raises(TypeError):
        value["nextLawfulAction"] = "CHANGE"
    with pytest.raises(ValueError):
        project_continuation(boundary=[])
    with pytest.raises(ValueError):
        project_continuation(boundary=boundary(), attempt=[] )


def test_persisted_projection_restart_and_canonical_reproducibility(tmp_path):
    run_id = "20261230T101911.629000000Z-73-abcdef12"
    value = project_continuation(
        boundary=boundary(), attempt=attempt(),
        classification=classification(), acceptance=acceptance("PARTIAL_EVIDENCE_RETAINED"),
    )
    with pytest.raises(ValueError, match="sourceRecords are required"):
        persist_continuation_projection(tmp_path, "20261230T101911.629000000Z-73-dead0012", value)
    path = persist_continuation_projection(
        tmp_path,
        run_id,
        value,
        boundary=boundary(),
        attempt=attempt(),
        classification=classification(),
        acceptance=acceptance("PARTIAL_EVIDENCE_RETAINED"),
    )
    assert path == tmp_path / ".dx" / "collab" / "runs" / run_id / "artifacts" / "issue-73-continuation.json"
    restored = load_continuation_projection(tmp_path, run_id)
    assert restored == value
    assert serialize_continuation_projection(restored) == serialize_continuation_projection(value)
    path.write_text(json.dumps(json.loads(path.read_text()), indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="noncanonical"):
        load_continuation_projection(tmp_path, run_id)
    path.write_text(serialize_continuation_projection(value).decode("utf-8"), encoding="utf-8")
    with pytest.raises(ValueError, match="plain continuation projection"):
        load_continuation_projection(tmp_path, run_id)


def test_publication_root_resolves_and_verifies_existing_accepted_unit(tmp_path):
    from collab.accepted_transition_publication import (
        publish_accepted_transition,
        resolve_current,
        verify_unit,
    )

    publication_helpers = runpy.run_path(
        str(ROOT / "tests" / "test_accepted_transition_publication.py")
    )
    accepted_value = publication_helpers["accepted"]()
    publication_root = tmp_path / "publication"
    published = publish_accepted_transition(
        publication_root,
        publication_helpers["inp"](accepted_value, bootstrap=True),
    )

    resolved = resolve_current(publication_root)
    assert resolved is not None
    verified = verify_unit(publication_root, resolved["unitKey"])

    projection = project_continuation(
        boundary={
            "boundaryId": accepted_value["controllingIdentities"]["boundary"],
            "status": "pending",
        },
        acceptance=accepted_value,
        publication_root=publication_root,
    )
    assert resolved["unitId"] == published.unit_id
    assert verified["manifest"]["unitKey"] == resolved["unitKey"]
    assert projection["publication"]["status"] == "published"
    assert projection["publication"]["unitId"] == published.unit_id
    assert projection["publication"]["unitKey"] == published.unit_key
    assert projection["nextLawfulAction"] == "REPLAY_ALREADY_COMPLETE"


def test_synthetic_acceptance_and_unbound_publication_cannot_advance():
    synthetic = acceptance("ACCEPTED")
    synthetic["acceptanceDecisionId"] = "sha256:result-acceptance:v1:" + "f" * 64
    with pytest.raises(ValueError, match="synthetic or unbound"):
        project_continuation(boundary=boundary(), acceptance=synthetic)

    authoritative = acceptance("ACCEPTED")
    unbound = dict(
        status="already-complete",
        unitId="sha256:publication:v1:" + "7" * 64,
        unitKey="7" * 64,
        resultingStateIdentity="sha256:v1:" + "8" * 64,
        acceptanceDecisionId="sha256:result-acceptance:v1:" + "f" * 64,
        priorStateIdentity=authoritative["controllingStateId"],
    )
    with pytest.raises(ValueError, match="acceptance mapping differs"):
        project_continuation(boundary=boundary(), acceptance=authoritative, publication=unbound)


def test_source_recomputation_acceptance_and_decision_id():
    from collab.result_acceptance import accept_collaboration_result

    boundary_id = "sha256:boundary:v1:" + "1" * 64
    state_id = "sha256:state:v1:" + "2" * 64
    result = {
        "schema": "collab/collaboration-result/v1",
        "normalizationVersion": "1",
        "boundaryId": boundary_id,
        "boundaryResponsibility": "IMPLEMENT_CANDIDATE",
        "inputCaptureId": "capture:test",
        "semanticStateId": state_id,
        "applicabilityIdentities": {},
        "responsibility": "IMPLEMENT_CANDIDATE",
        "outcome": "partial",
        "claims": [],
        "reportedObservations": [{"id": "obs", "description": "observed"}],
        "candidates": [],
        "artifacts": [],
        "receipts": [],
        "verificationEvidence": [],
        "changedPaths": [],
        "mutationEvidence": [],
        "diagnostics": [],
        "obligationClaims": [],
        "completeness": "partial",
        "limitations": [],
        "documentationImpact": [],
        "requestedNextResponsibility": {
            "responsibility": "ASSESS_RESULT",
            "prerequisites": [],
            "advisory": True,
        },
    }
    control = {
        "identities": {
            "boundary": boundary_id,
            "state": state_id,
            "responsibility": "IMPLEMENT_CANDIDATE",
        },
        "authorizedPaths": [],
        "liveEvidence": [{"subject": "repository", "passed": True}],
        "changedPathEvidence": {"passed": True, "paths": []},
        "prohibitedEffectEvidence": {"passed": True},
        "obligations": [],
    }
    recomputed = accept_collaboration_result(result, control).value
    mismatched = dict(recomputed)
    mismatched["acceptanceDecisionId"] = "sha256:result-acceptance:v1:" + "f" * 64
    with pytest.raises(ValueError, match="differs|synthetic"):
        project_continuation(
            boundary=boundary(),
            result=result,
            control=control,
            decision_id=recomputed["acceptanceDecisionId"],
            acceptance=mismatched,
        )


def test_attempt_and_classifier_reconstructed_at_restart(tmp_path):
    from collab.boundary_attempts import create_boundary_attempt
    from collab.boundary_contracts import create_boundary_descriptor
    from collab.continuation_classification import classify_continuation

    ids = {
        "baseline": "sha256:baseline:v1:" + "a" * 64,
        "configuration": "sha256:configuration:v1:" + "b" * 64,
        "validator": "sha256:validator:v1:" + "c" * 64,
        "state": "sha256:state:v1:" + "d" * 64,
        "intent": "sha256:intent:v1:" + "e" * 64,
        "authority": "sha256:authority:v1:" + "f" * 64,
        "obligation": "sha256:obligation:v1:" + "0" * 64,
        "subject": "sha256:subject:v1:" + "2" * 64,
    }
    authority_boundary = create_boundary_descriptor(
        responsibility="Issue 73",
        scope=["collab", "tests"],
        identities=ids,
        limitations=[],
    ).value
    attempt_inputs = {
        "boundary": authority_boundary,
        "operation_plan": ["prepare", "validate"],
        "operation_plan_authority": {
            "completenessEstablished": True,
            "scopeConformityEstablished": True,
        },
        "operations": [
            {"operationId": "prepare", "ordinal": 0, "status": "COMPLETED"},
            {"operationId": "validate", "ordinal": 1, "status": "NOT_ATTEMPTED"},
        ],
        "receipts": [],
        "applicability_context": {
            "candidateIdentity": "sha256:candidate:v1:" + "1" * 64,
            "configurationIdentity": ids["configuration"],
            "validatorIdentity": ids["validator"],
        },
    }
    reconstructed_attempt = create_boundary_attempt(**attempt_inputs)
    classification_source = {
        "boundary": authority_boundary,
        "candidateIdentity": "sha256:candidate:v1:" + "1" * 64,
        "configurationIdentity": ids["configuration"],
        "validatorIdentity": ids["validator"],
        "attemptState": "PARTIAL",
    }
    reconstructed_classification = classify_continuation(classification_source)

    run_id = "20261230T101911.629000000Z-73-abcd1234"
    persist_continuation_projection(
        tmp_path,
        run_id,
        boundary=authority_boundary,
        attempt_inputs=attempt_inputs,
        classification_source=classification_source,
    )
    restored = load_continuation_projection(tmp_path, run_id)
    assert restored["work"]["attemptId"] == reconstructed_attempt["attemptId"]
    assert restored["continuation"]["classifierIdentity"] == reconstructed_classification["classifierIdentity"]


@pytest.mark.parametrize(
    ("outcome", "publication_status", "expected"),
    [
        ("BLOCKED_EVIDENCE_RETAINED", None, "PARTIAL_CONTINUATION"),
        ("FAILED_EVIDENCE_RETAINED", None, "PARTIAL_CONTINUATION"),
        ("STALE_REJECTED", "stale", "REOBSERVE_STATE"),
        ("STRUCTURALLY_INVALID", None, "REPAIR_CANDIDATE"),
        ("REQUIRES_CANDIDATE_REPAIR", None, "REPAIR_CANDIDATE"),
        ("ACCEPTED", "already-complete", "REPLAY_ALREADY_COMPLETE"),
    ],
)
def test_partial_failed_stale_and_already_complete_matrix(outcome, publication_status, expected):
    source = acceptance(outcome)
    kwargs = {"boundary": boundary(), "acceptance": source}
    if publication_status:
        kwargs["publication"] = {
            "status": publication_status,
            **(
                {
                    "unitId": "sha256:publication:v1:" + "7" * 64,
                    "unitKey": "7" * 64,
                    "resultingStateIdentity": "sha256:v1:" + "8" * 64,
                    "acceptanceDecisionId": source["acceptanceDecisionId"],
                    "priorStateIdentity": source["controllingStateId"],
                }
                if publication_status == "already-complete"
                else {}
            ),
        }
    assert project_continuation(**kwargs)["nextLawfulAction"] == expected
