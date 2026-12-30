from pathlib import Path

import pytest

from collab.compatibility_profiles import (
    compatibility_profile,
    semantic_kernel_contracts,
    semantic_kernel_files,
)


ROOT = Path(__file__).resolve().parents[1]


def test_lead_and_senior_map_to_kernel_actions_without_state_authority():
    lead = compatibility_profile("legacy-lead-selection")
    senior = compatibility_profile("legacy-senior-implementation")

    assert lead["semanticAction"] == "SELECT_INCREMENT"
    assert senior["semanticAction"] == "CONTINUE_CANDIDATE"
    assert lead["workflowStateAuthority"] == senior["workflowStateAuthority"] == "NONE"
    assert lead["legacyAcceptanceSemantics"] == senior["legacyAcceptanceSemantics"] == (
        "package-validation-only; not Result Acceptance"
    )
    assert lead["stateOwner"] == senior["stateOwner"]
    assert "nextConversation" in lead["compatibilityAdapters"]
    assert "delivery-brief.md" in senior["compatibilityAdapters"]
    assert all(
        contract["id"] in lead["primaryContracts"]
        and contract["id"] in senior["primaryContracts"]
        for contract in semantic_kernel_contracts()
    )
    assert not any(
        "lead" in contract.lower() or "senior" in contract.lower()
        for contract in lead["primaryContracts"] + senior["primaryContracts"]
    )


def test_profile_is_a_detached_projection_and_rejects_unknown_role():
    first = compatibility_profile("legacy-lead-selection")
    first["primaryContracts"].clear()
    assert compatibility_profile("legacy-lead-selection")["primaryContracts"]

    with pytest.raises(ValueError, match="unsupported compatibility profile"):
        compatibility_profile("lead")


def test_kernel_package_sources_include_authoritative_docs_and_schemas():
    files = semantic_kernel_files(ROOT)
    contracts = semantic_kernel_contracts()

    expected = set()
    for contract in contracts:
        expected.add(f"repository/{contract['document']}")
        expected.add(f"repository/{contract['schema']}")
    assert set(files) == expected


def test_current_state_contract_distinguishes_kickstart_from_publication_resolution():
    contract = (ROOT / "docs/contracts/current-state.md").read_text(encoding="utf-8")
    assert "`collab-chat-start.sh` and `collab-chat-accept.sh`" in contract
    assert "`collab-chat-kickstart.sh` remains a three-file compatibility bootstrap" in contract
    assert "does not resolve `CURRENT`" in contract
