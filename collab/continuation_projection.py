"""Pure read-only projection of existing Issue #73 continuation records."""
from __future__ import annotations

import json
import hashlib
import re
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

from jsonschema import Draft202012Validator

from .filesystem import atomic_write_bytes, reject_symlink


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze(item) for item in value)
    return value


def _canonical(value: Any) -> bytes:
    return json.dumps(
        _plain(value), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


CONTINUATION_ARTIFACT_NAME = "issue-73-continuation.json"
RUN_ID = re.compile(r"^[0-9]{8}T[0-9]{6}\.[0-9]{9}Z-[0-9]+-[0-9a-f]{8}$")
PUBLICATION_ID = re.compile(r"^sha256:publication:v1:([0-9a-f]{64})$")


def _acceptance_id(value: Mapping[str, Any]) -> str:
    material = dict(value)
    material.pop("acceptanceDecisionId", None)
    digest = hashlib.sha256(
        json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    return "sha256:result-acceptance:v1:" + digest


def _validate_acceptance(authority: Mapping[str, Any], boundary_id: str) -> None:
    from .result_acceptance import SCHEMA
    from pathlib import Path

    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "result-acceptance.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors = sorted(Draft202012Validator(schema).iter_errors(authority), key=lambda error: list(error.path))
    if errors:
        raise ValueError(f"acceptance schema invalid: {errors[0].message}")
    if authority.get("schema") != SCHEMA:
        raise ValueError("acceptance is not an authoritative ResultAcceptance")
    decision_id = _text(authority.get("acceptanceDecisionId"))
    if decision_id is None or _acceptance_id(authority) != decision_id:
        raise ValueError("acceptance decision identity is synthetic or unbound")
    identities = authority.get("controllingIdentities")
    if not isinstance(identities, Mapping) or identities.get("boundary") != boundary_id:
        raise ValueError("acceptance boundary identity is unbound")


def _recompute_acceptance(
    result: Any,
    control: Mapping[str, Any],
    decision_id: str | None,
    authority: Mapping[str, Any] | None,
    boundary_id: str,
) -> Mapping[str, Any]:
    from .result_acceptance import accept_collaboration_result

    accepted = accept_collaboration_result(result, control, decision_id)
    recomputed = dict(accepted.value)
    if authority is not None and _canonical(authority) != _canonical(recomputed):
        raise ValueError("acceptance differs from recomputed source records")
    _validate_acceptance(recomputed, boundary_id)
    return recomputed


def _reconstruct_attempt(attempt_inputs: Mapping[str, Any]) -> Mapping[str, Any]:
    from .boundary_attempts import create_boundary_attempt
    source = dict(attempt_inputs)
    aliases = {
        "operationPlan": "operation_plan",
        "operationPlanAuthority": "operation_plan_authority",
        "applicabilityContext": "applicability_context",
    }
    normalized = {aliases.get(key, key): value for key, value in source.items()}
    return create_boundary_attempt(**normalized)


def _recompute_classification(classification_source: Mapping[str, Any]) -> Mapping[str, Any]:
    from .continuation_classification import classify_continuation
    return classify_continuation(classification_source)


def _read_actual_publication(publication_root: Path) -> Mapping[str, Any] | None:
    from .accepted_transition_publication import resolve_current, verify_unit

    resolved = resolve_current(publication_root)
    if resolved is None:
        return None
    verified = verify_unit(publication_root, resolved["unitKey"])
    manifest = dict(verified["manifest"])
    current = verified["currentState"]
    return {
        "status": "published",
        "unitId": manifest["unitId"],
        "unitKey": manifest["unitKey"],
        "resultingStateIdentity": current["stateIdentity"],
        "acceptanceDecisionId": manifest["acceptanceDecisionId"],
        "priorStateIdentity": manifest["priorStateIdentity"],
    }


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value and value == value.strip() else None


def project_continuation(
    *,
    boundary: Mapping[str, Any],
    attempt: Mapping[str, Any] | None = None,
    classification: Mapping[str, Any] | None = None,
    acceptance: Mapping[str, Any] | None = None,
    publication: Mapping[str, Any] | None = None,
    result: Any = None,
    collaboration_result: Any = None,
    collaborationResult: Any = None,
    control: Mapping[str, Any] | None = None,
    decision_id: str | None = None,
    acceptanceDecisionId: str | None = None,
    attempt_inputs: Mapping[str, Any] | None = None,
    boundary_attempt_inputs: Mapping[str, Any] | None = None,
    classification_source: Mapping[str, Any] | None = None,
    classificationSource: Mapping[str, Any] | None = None,
    publication_root: Path | str | None = None,
    publicationRoot: Path | str | None = None,
) -> Mapping[str, Any]:
    """Compose existing identities and states into one immutable read-only projection."""
    if not isinstance(boundary, Mapping):
        raise ValueError("boundary must be a mapping")
    boundary_id = _text(boundary.get("boundaryId"))
    if boundary_id is None:
        raise ValueError("boundaryId is required")
    if attempt is not None and not isinstance(attempt, Mapping):
        raise ValueError("attempt must be a mapping")
    if classification is not None and not isinstance(classification, Mapping):
        raise ValueError("classification must be a mapping")
    if acceptance is not None and not isinstance(acceptance, Mapping):
        raise ValueError("acceptance must be a mapping")
    if publication is not None and not isinstance(publication, Mapping):
        raise ValueError("publication must be a mapping")

    attempt_inputs = attempt_inputs if attempt_inputs is not None else boundary_attempt_inputs
    classification_source = classification_source if classification_source is not None else classificationSource
    if attempt_inputs is not None:
        reconstructed_attempt = _reconstruct_attempt(attempt_inputs)
        if attempt is not None and _canonical(attempt) != _canonical(reconstructed_attempt):
            raise ValueError("attempt differs from reconstructed source records")
        attempt = reconstructed_attempt
    if classification_source is not None:
        reconstructed_classification = _recompute_classification(classification_source)
        if classification is not None and _canonical(classification) != _canonical(reconstructed_classification):
            raise ValueError("classification differs from recomputed classificationSource")
        classification = reconstructed_classification

    source_result = collaborationResult if collaborationResult is not None else (
        collaboration_result if collaboration_result is not None else result
    )
    decision = acceptanceDecisionId if decision_id is None else decision_id
    if source_result is not None:
        if control is None or not isinstance(control, Mapping):
            raise ValueError("acceptance control source is required")
        recomputed_acceptance = _recompute_acceptance(
            source_result, control, decision, acceptance, boundary_id
        )
        acceptance = recomputed_acceptance

    attempt_value = dict(attempt or {})
    classification_value = dict(classification or {})
    acceptance_value = dict(acceptance or {})
    publication_value = dict(publication or {})
    actual_publication_root = publication_root if publication_root is not None else publicationRoot
    if actual_publication_root is not None:
        actual_publication = _read_actual_publication(Path(actual_publication_root))
        if actual_publication is not None:
            publication_value = actual_publication
    if acceptance_value:
        _validate_acceptance(acceptance_value, boundary_id)
    if publication_value:
        status = publication_value.get("status")
        if status not in ("published", "already-complete", "stale", "failed"):
            raise ValueError("publication status is not authoritative")
        if status in ("published", "already-complete"):
            if not acceptance_value:
                raise ValueError("publication replay requires authoritative acceptance")
            if acceptance_value.get("outcome") != "ACCEPTED" or not acceptance_value.get("transitionEligible"):
                raise ValueError("publication mapping is not accepted authority")
            unit_id = _text(publication_value.get("unitId"))
            unit_key = _text(publication_value.get("unitKey"))
            if unit_id is None or unit_key is None:
                raise ValueError("publication identity is unbound")
            match = PUBLICATION_ID.fullmatch(unit_id)
            if match is None or match.group(1) != unit_key:
                raise ValueError("publication semantic identity and unit key differ")
            if publication_value.get("acceptanceDecisionId") != acceptance_value.get("acceptanceDecisionId"):
                raise ValueError("publication acceptance mapping differs")
            if publication_value.get("priorStateIdentity") != acceptance_value.get("controllingStateId"):
                raise ValueError("publication prior state differs from accepted authority")

    operations = attempt_value.get("operations", [])
    completed = sorted(
        item["operationId"] for item in operations
        if isinstance(item, Mapping) and item.get("status") == "COMPLETED"
    )
    partial = sorted(
        item["operationId"] for item in operations
        if isinstance(item, Mapping) and item.get("status") == "NOT_ATTEMPTED"
    )
    failed = []
    for item in operations:
        if isinstance(item, Mapping) and item.get("status") == "FAILED":
            failed.append({
                "operationId": item["operationId"],
                "code": item.get("failure", {}).get("code"),
                "owner": item.get("failure", {}).get("owner"),
            })

    work = {
        "attemptId": attempt_value.get("attemptId"),
        "operationPlanIdentity": attempt_value.get("operationPlanIdentity"),
        "completedOperationIds": completed,
        "partialOperationIds": partial,
        "failedOperations": sorted(failed, key=lambda item: item["operationId"]),
        "resumeOperationId": attempt_value.get("resumeOperationId"),
        "automaticContinuationAllowed": attempt_value.get("automaticContinuationAllowed"),
    }

    acceptance_state = None
    if acceptance_value:
        acceptance_state = {
            "outcome": acceptance_value.get("outcome"),
            "acceptanceDecisionId": acceptance_value.get("acceptanceDecisionId"),
            "transitionEligible": acceptance_value.get("transitionEligible"),
            "lawfulContinuation": acceptance_value.get("lawfulContinuation"),
            "controllingStateId": acceptance_value.get("controllingStateId"),
            "captureId": acceptance_value.get("captureId"),
            "retainedPartialEvidence": acceptance_value.get("retainedPartialEvidence", []),
            "unsatisfiedObligations": acceptance_value.get("unsatisfiedObligations", []),
            "diagnostics": acceptance_value.get("diagnostics", []),
        }

    continuation = None
    if classification_value:
        continuation = {
            "classifierIdentity": classification_value.get("classifierIdentity"),
            "decision": classification_value.get("decision"),
            "blockedOperations": classification_value.get("blockedOperations", []),
            "missingDomains": classification_value.get("missingDomains", []),
            "applicability": classification_value.get("applicability"),
            "diagnostics": classification_value.get("diagnostics", []),
        }

    publication_state = None
    if publication_value:
        publication_state = {
            "status": publication_value.get("status"),
            "unitId": publication_value.get("unitId"),
            "unitKey": publication_value.get("unitKey"),
            "resultingStateIdentity": publication_value.get("resultingStateIdentity"),
        }

    outcome = acceptance_state["outcome"] if acceptance_state else None
    lawful = acceptance_state["lawfulContinuation"] if acceptance_state else None
    status = publication_state["status"] if publication_state else None

    if status in ("published", "already-complete"):
        next_action = "REPLAY_ALREADY_COMPLETE"
    elif status == "stale":
        next_action = "REOBSERVE_STATE"
    elif status == "failed":
        next_action = "REPAIR_PUBLICATION"
    elif outcome == "ACCEPTED" and acceptance_state["transitionEligible"]:
        next_action = "PUBLISH_TRANSITION"
    elif outcome in (
        "PARTIAL_EVIDENCE_RETAINED", "BLOCKED_EVIDENCE_RETAINED",
        "FAILED_EVIDENCE_RETAINED", "STALE_REJECTED",
        "STRUCTURALLY_INVALID", "REQUIRES_LIVE_REOBSERVATION",
        "REQUIRES_CANDIDATE_REPAIR",
    ):
        next_action = lawful or "REPAIR_CANDIDATE"
    elif continuation:
        next_action = continuation["decision"]
    elif failed:
        next_action = "REPAIR_NARROW_FAILURE"
    elif partial:
        next_action = "RESUME_PARTIAL_BOUNDARY"
    else:
        next_action = "EXECUTE_BOUNDARY"

    prerequisites = sorted(set(
        (continuation["blockedOperations"] if continuation else [])
        + (continuation["missingDomains"] if continuation else [])
        + (acceptance_state["unsatisfiedObligations"] if acceptance_state else [])
    ))

    required_evidence = []
    if attempt_value.get("attemptId"):
        required_evidence.append("boundary-attempt:attemptId")
    if classification_value:
        required_evidence.append("continuation:classifierIdentity")
    if acceptance_value:
        required_evidence.append("result-acceptance:acceptanceDecisionId")
        required_evidence.append("result-acceptance:controllingIdentities")
    if status == "published" or status == "already-complete":
        required_evidence.append("publication:unitId")
    if outcome == "REQUIRES_LIVE_REOBSERVATION" or status == "stale":
        required_evidence.append("live-evidence:reobservation")
    if outcome in ("FAILED_EVIDENCE_RETAINED", "STALE_REJECTED", "STRUCTURALLY_INVALID"):
        required_evidence.append("candidate-result:repair-evidence")
    if partial:
        required_evidence.append("boundary-attempt:resumeOperationId")

    identities = {
        "boundary": boundary_id,
        "attempt": attempt_value.get("attemptId"),
        "classifier": classification_value.get("classifierIdentity"),
        "acceptance": acceptance_value.get("acceptanceDecisionId"),
        "publication": publication_state["unitId"] if publication_state else None,
        "state": acceptance_state["controllingStateId"] if acceptance_state else None,
    }

    result = {
        "activeBoundary": {
            "boundaryId": boundary_id,
            "status": boundary.get("status", "pending"),
        },
        "work": work,
        "acceptance": acceptance_state,
        "continuation": continuation,
        "publication": publication_state,
        "nextLawfulAction": next_action,
        "prerequisites": prerequisites,
        "requiredReturnEvidence": sorted(set(required_evidence)),
        "identityReferences": {key: value for key, value in identities.items() if value is not None},
        "reproducibility": {
            "method": "canonical-utf8-json-sorted-keys",
            "freshProjection": "same supplied existing records produce the same mapping",
        },
    }
    return _freeze(result)


def serialize_continuation_projection(value: Mapping[str, Any]) -> bytes:
    """Return canonical UTF-8 bytes for one projected continuation artifact."""
    return _canonical(value)


def _continuation_artifact_path(repository_root: Path, run_id: str) -> Path:
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("unsafe or noncanonical run id")
    root = Path(repository_root)
    if root.is_symlink():
        raise ValueError("repository root is a symlink")
    return root / ".dx" / "collab" / "runs" / run_id / "artifacts" / CONTINUATION_ARTIFACT_NAME


def persist_continuation_projection(
    repository_root: Path,
    run_id: str,
    projection: Mapping[str, Any] | None = None,
    **projection_inputs: Any,
) -> Path:
    """Persist one projection in the existing Issue #73 run-artifact storage pattern."""
    path = _continuation_artifact_path(Path(repository_root), run_id)
    reject_symlink(path.parent, description="continuation artifact directory")
    reject_symlink(path, description="continuation artifact")
    source_keys = (
        "boundary", "attempt", "classification", "acceptance",
        "result", "collaboration_result", "collaborationResult", "control",
        "decision_id", "acceptanceDecisionId",
        "attempt_inputs", "boundary_attempt_inputs",
        "classification_source", "classificationSource",
        "publication", "publication_root", "publicationRoot",
    )
    source_records = {
        key: _plain(value)
        for key, value in projection_inputs.items()
        if key in source_keys and value is not None
    }
    if not source_records:
        raise ValueError("sourceRecords are required; plain projection persistence is unsupported")
    for key in ("publication_root", "publicationRoot"):
        if key in source_records:
            source_records[key] = str(source_records[key])
    reconstructed = project_continuation(**projection_inputs)
    if projection is not None:
        if not isinstance(projection, Mapping):
            raise ValueError("projection must be a mapping")
        if _canonical(projection) != _canonical(reconstructed):
            raise ValueError("projection differs from reconstructed source records")
    else:
        projection = reconstructed
    artifact = {"sourceRecords": source_records, "projection": _plain(projection)}
    data = _canonical(artifact)
    atomic_write_bytes(path, data)
    return path


def load_continuation_projection(repository_root: Path, run_id: str) -> Mapping[str, Any]:
    """Load a persisted projection for restart without chat-history reconstruction."""
    path = _continuation_artifact_path(Path(repository_root), run_id)
    reject_symlink(path, description="continuation artifact")
    if not path.is_file():
        raise FileNotFoundError("persisted continuation artifact is missing")
    data = path.read_bytes()
    try:
        value = json.loads(data.decode("utf-8"))
    except Exception as exc:
        raise ValueError("persisted continuation artifact is malformed") from exc
    if _canonical(value) != data:
        raise ValueError("persisted continuation artifact is noncanonical")
    if not isinstance(value, Mapping) or set(value) != {"sourceRecords", "projection"}:
        raise ValueError("plain continuation projection artifacts are unsupported")
    source_records = value["sourceRecords"]
    stored_projection = value["projection"]
    if not isinstance(source_records, Mapping) or not source_records:
        raise ValueError("persisted continuation source envelope is malformed")
    if not isinstance(stored_projection, Mapping):
        raise ValueError("persisted continuation source envelope is malformed")
    source = dict(source_records)
    for key in ("publication_root", "publicationRoot"):
        if key in source:
            source[key] = Path(source[key])
    reconstructed = project_continuation(**source)
    if _canonical(reconstructed) != _canonical(stored_projection):
        raise ValueError("persisted continuation projection differs from reconstructed source records")
    return _freeze(reconstructed)
