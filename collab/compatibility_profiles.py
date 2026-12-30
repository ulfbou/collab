"""Compatibility projections for the legacy Lead and Senior workflows."""
from __future__ import annotations

import copy
from pathlib import Path


_KERNEL_CONTRACTS = (
    {
        "id": "currentState",
        "document": "docs/contracts/current-state.md",
        "schema": "schemas/current-state.schema.json",
    },
    {
        "id": "developmentIntent",
        "document": "docs/contracts/development-intent.md",
        "schema": "schemas/development-intent.schema.json",
    },
    {
        "id": "authoritySet",
        "document": "docs/contracts/development-intent.md",
        "schema": "schemas/authority-set.schema.json",
    },
    {
        "id": "boundaryDescriptor",
        "document": "docs/contracts/boundaries.md",
        "schema": "schemas/boundary-descriptor.schema.json",
    },
    {
        "id": "receipt",
        "document": "docs/contracts/receipts.md",
        "schema": "schemas/receipt.schema.json",
    },
    {
        "id": "collaborationResult",
        "document": "docs/contracts/collaboration-result.md",
        "schema": "schemas/collaboration-result.schema.json",
    },
    {
        "id": "resultAcceptance",
        "document": "docs/contracts/result-acceptance.md",
        "schema": "schemas/result-acceptance.schema.json",
    },
    {
        "id": "obligationSet",
        "document": "docs/contracts/obligation-set.md",
        "schema": "schemas/obligation-set.schema.json",
    },
)

_PROFILES = {
    "legacy-lead-selection": {
        "schemaVersion": "1.0",
        "profileId": "legacy-lead-selection",
        "legacyRole": "Lead",
        "semanticAction": "SELECT_INCREMENT",
        "workflowStateAuthority": "NONE",
        "legacyAcceptanceSemantics": "package-validation-only; not Result Acceptance",
        "stateOwner": "Current State and Result Acceptance contracts",
        "primaryContracts": [
            "currentState",
            "developmentIntent",
            "authoritySet",
            "boundaryDescriptor",
            "receipt",
            "collaborationResult",
            "resultAcceptance",
            "obligationSet",
        ],
        "compatibilityAdapters": [
            "selection.json",
            "decision.md",
            "delivery-brief.md",
            "senior-kickstart.md",
            "required-evidence.json",
            "schemas/lead-selection.schema.json",
            "schemas/lead-output-contract.schema.json",
            "nextConversation",
        ],
    },
    "legacy-senior-implementation": {
        "schemaVersion": "1.0",
        "profileId": "legacy-senior-implementation",
        "legacyRole": "Senior",
        "semanticAction": "CONTINUE_CANDIDATE",
        "workflowStateAuthority": "NONE",
        "legacyAcceptanceSemantics": "package-validation-only; not Result Acceptance",
        "stateOwner": "Current State and Result Acceptance contracts",
        "primaryContracts": [
            "currentState",
            "developmentIntent",
            "authoritySet",
            "boundaryDescriptor",
            "receipt",
            "collaborationResult",
            "resultAcceptance",
            "obligationSet",
        ],
        "compatibilityAdapters": [
            "delivery-brief.md",
            "senior-kickstart.md",
            "collab-delivery-run.sh",
            "Lead return handoff",
        ],
    },
}


def compatibility_profile(profile_id: str) -> dict:
    """Return a detached profile projection with no workflow state."""
    try:
        return copy.deepcopy(_PROFILES[profile_id])
    except KeyError as exc:
        raise ValueError(f"unsupported compatibility profile: {profile_id}") from exc


def semantic_kernel_files(root: Path) -> dict[str, bytes]:
    """Load the authoritative contracts and schemas embedded in generated packages."""
    files: dict[str, bytes] = {}
    for contract in _KERNEL_CONTRACTS:
        for source in (contract["document"], contract["schema"]):
            path = root / source
            if not path.is_file() or path.is_symlink():
                raise FileNotFoundError(f"required semantic-kernel contract is missing or unsafe: {source}")
            data = path.read_bytes()
            files[f"repository/{source}"] = (
                data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            )
    return files


def semantic_kernel_contracts() -> list[dict[str, str]]:
    """Return the contract identities represented by each compatibility profile."""
    return [
        {
            "id": item["id"],
            "document": item["document"],
            "schema": item["schema"],
        }
        for item in _KERNEL_CONTRACTS
    ]
