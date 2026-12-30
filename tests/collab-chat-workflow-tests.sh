#!/usr/bin/env bash
set -Eeuo pipefail

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
export COLLAB_SOURCE_ROOT="$HERE"

cd "$TMP"
git init -q
git config user.name Test
git config user.email test@example.invalid
git remote add origin https://github.com/example/chat-workflow.git
printf '# Repository\n' > README.md
git add README.md
git commit -qm init
git branch -M main
mkdir -p .git/refs/remotes/origin bin
printf 'ref: refs/remotes/origin/main\n' > .git/refs/remotes/origin/HEAD
cat > bin/gh <<'EOF'
#!/usr/bin/env bash
if [[ ${1:-} == auth && ${2:-} == status ]]; then exit 1; fi
exit 99
EOF
chmod +x bin/gh
export COLLAB_GH_BIN="$PWD/bin/gh"

python3 - <<'PY'
import importlib.util
import json
import os
import runpy
import sys
import tempfile
from pathlib import Path

source = Path(os.environ["COLLAB_SOURCE_ROOT"])
sys.path.insert(0, str(source))
evidence_spec = importlib.util.spec_from_file_location("evidence", source / "collab-evidence.py")
evidence = importlib.util.module_from_spec(evidence_spec)
evidence_spec.loader.exec_module(evidence)
model = evidence.collect(
    root=Path("."),
    repo="example/chat-workflow",
    includes=[],
    excludes=[],
    max_bytes=262144,
    recent=20,
    github=False,
    relationships={"providers": [], "consumers": []},
    recent_closed=20,
)
prior = evidence.current_state_record(model)
acceptance_helpers = runpy.run_path(str(source / "tests/test_result_acceptance.py"))
result = acceptance_helpers["result"]()
control = acceptance_helpers["control"]()
result["semanticStateId"] = prior["stateIdentity"]
control["identities"]["state"] = prior["stateIdentity"]
from collab.accepted_transition_publication import PublicationInput, publish_accepted_transition, resolve_current
decision = acceptance_helpers["accept_collaboration_result"](result, control).value
assert decision["outcome"] == "ACCEPTED", decision["diagnostics"]
root = Path(".dx/collab/semantic-publication")
root.parent.mkdir(parents=True, exist_ok=True)
publish_accepted_transition(
    root,
    PublicationInput(prior, decision, decision["controllingIdentities"], {}, {}, bootstrap=True),
)
resolved = resolve_current(root)
assert resolved is not None
assert resolved["currentState"]["acceptedHistory"]
(Path("published-current-state.json")).write_text(
    __import__("json").dumps(resolved["currentState"], sort_keys=True),
    encoding="utf-8",
)
PY

before=$(find . -mindepth 1 -not -path './.git*' -printf '%P\t%y\t%s\n' | sort)
"$HERE/collab-chat-start.sh" --repo example/chat-workflow --no-github --dry-run >/dev/null
after=$(find . -mindepth 1 -not -path './.git*' -printf '%P\t%y\t%s\n' | sort)
[[ $before == "$after" ]]
printf 'PASS: start dry-run performs no writes\n'

"$HERE/collab-chat-start.sh" --repo example/chat-workflow --no-github >/dev/null
test -s .dx/collab/lead-chat-start.dx.txt
grep -q '^%%DX v2.0.0$' .dx/collab/lead-chat-start.dx.txt
grep -q '^%%FILE path="repository-state.json" readonly="true"' .dx/collab/lead-chat-start.dx.txt
grep -q '^%%FILE path="repository-evidence.dx.txt" readonly="true"' .dx/collab/lead-chat-start.dx.txt
python3 - <<'PY'
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

source = Path(os.environ["COLLAB_SOURCE_ROOT"])
sys.path.insert(0, str(source))
evidence_spec = importlib.util.spec_from_file_location("evidence", source / "collab-evidence.py")
evidence = importlib.util.module_from_spec(evidence_spec)
evidence_spec.loader.exec_module(evidence)
spec = importlib.util.spec_from_file_location(
    "chat", os.path.join(os.environ["COLLAB_SOURCE_ROOT"], "collab-chat.py")
)
chat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chat)
package, _ = chat.dx_parse(Path(".dx/collab/lead-chat-start.dx.txt"))
profile = json.loads(package["compatibility-profile.json"])
state = json.loads(package["current-state.json"])
manifest = json.loads(package["manifest.json"])
fresh = json.loads(package["fresh-current-state-capture.json"])
source_model = evidence.collect(
    root=Path("."),
    repo="example/chat-workflow",
    includes=[],
    excludes=[],
    max_bytes=262144,
    recent=20,
    github=False,
    relationships={"providers": [], "consumers": []},
    recent_closed=20,
)
source_model["github"] = {
    "schemaVersion": "1.0",
    "repository": "example/chat-workflow",
    "requested": True,
    "available": True,
    "selectedIssueRequested": False,
    "queryStatus": {
        "repository": "ok",
        "openIssues": "ok",
        "openPullRequests": "ok",
        "recentlyMergedPullRequests": "ok",
        "labels": "ok",
        "milestones": "ok",
        "selectedIssue": "not_applicable",
    },
    "errors": [],
    "data": {
        "repository": {"nameWithOwner": "example/chat-workflow"},
        "openIssues": [{
            "number": 7,
            "title": "Implement chat workflow",
            "body": "Implement the bounded chat workflow.",
            "state": "OPEN",
            "labels": [],
            "milestone": None,
        }],
        "openPullRequests": [],
        "recentlyMergedPullRequests": [],
        "labels": [],
        "milestones": [],
    },
    "selectedIssue": None,
}
fresh = evidence.current_state_record(source_model)
manifest["freshCaptureId"] = fresh["captureId"]
package["manifest.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8") + b"\n"
package["fresh-current-state-capture.json"] = json.dumps(
    fresh, sort_keys=True
).encode("utf-8") + b"\n"
Path("fresh-current-state-capture.json").write_bytes(
    package["fresh-current-state-capture.json"]
)
Path(".dx/collab/lead-chat-start.dx.txt").write_bytes(chat.dx_pack(package, True))
assert profile["profileId"] == manifest["compatibilityProfile"] == "legacy-lead-selection"
assert profile["semanticAction"] == "SELECT_INCREMENT"
assert profile["workflowStateAuthority"] == "NONE"
assert manifest["stateSource"] == "accepted-publication"
published = json.loads(Path("published-current-state.json").read_text())
assert state == published
assert state["stateIdentity"] == manifest["stateIdentity"]
assert state["captureId"] == manifest["captureId"]
assert manifest["freshCaptureId"] == fresh["captureId"]
chat.validate_lead_start_manifest(
    package, "example/chat-workflow", manifest["evidenceHead"], state, fresh
)
assert state["acceptedHistory"]
assert fresh["acceptedHistory"] == []
assert fresh["captureId"] != state["captureId"]
later_fresh = evidence.current_state_record(source_model)
assert later_fresh["captureId"] != fresh["captureId"]
continued, later_capture = chat.current_state_for_handoff(
    Path("."), later_fresh, state, fresh
)
assert continued == published
assert later_capture == later_fresh
assert later_capture["captureId"] != fresh["captureId"]
issue = {
    "repository": "example/chat-workflow",
    "number": 7,
    "title": "Implement chat workflow",
    "body": "Implement the bounded chat workflow.",
    "state": "OPEN",
    "labels": [],
    "milestone": None,
}
chat.validate_issue_source(issue, "example/chat-workflow", fresh)
with __import__("contextlib").suppress(chat.Error):
    chat.validate_issue_source({**issue, "body": "unobserved edit"}, "example/chat-workflow", fresh)
    raise AssertionError("an issue observation absent from hosted evidence was accepted")
offline_model = evidence.collect(
    root=Path("."),
    repo="example/chat-workflow",
    includes=[],
    excludes=[],
    max_bytes=262144,
    recent=20,
    github=False,
    relationships={"providers": [], "consumers": []},
    recent_closed=20,
)
offline_capture = evidence.current_state_record(offline_model)
same_observations_capture = evidence.current_state_record(source_model)
with tempfile.TemporaryDirectory() as publication_root:
    continued, extra_capture = chat.current_state_for_handoff(
        Path(publication_root), same_observations_capture, fresh, fresh
    )
assert continued == same_observations_capture and extra_capture is None
assert continued["captureId"] != fresh["captureId"]
try:
    chat.current_state_for_handoff(Path(publication_root), offline_capture, fresh, fresh)
except chat.Error as exc:
    assert "initial fresh-state mismatch" in str(exc)
else:
    raise AssertionError("materially different initial local observations were accepted")
different_repo_model = json.loads(json.dumps(source_model))
different_repo_model["git"]["repository"] = "other/repository"
different_repo = evidence.current_state_record(different_repo_model)
try:
    chat.current_state_for_handoff(Path(publication_root), different_repo, fresh, fresh)
except chat.Error as exc:
    assert "repository identity differs" in str(exc)
else:
    raise AssertionError("an initial repository identity mismatch was accepted")
different_head_model = json.loads(json.dumps(source_model))
different_head_model["git"]["head"] = "b" * 40
different_head = evidence.current_state_record(different_head_model)
try:
    chat.current_state_for_handoff(Path(publication_root), different_head, fresh, fresh)
except chat.Error as exc:
    assert "repository HEAD differs" in str(exc)
else:
    raise AssertionError("an initial repository HEAD mismatch was accepted")
substituted_capture = json.loads(json.dumps(fresh))
substituted_capture["captureId"] = "capture:20261230T150000.000000Z-00000000"
try:
    chat.validate_lead_start_manifest(
        {**package, "fresh-current-state-capture.json": json.dumps(substituted_capture).encode()},
        "example/chat-workflow", manifest["evidenceHead"], state, substituted_capture
    )
except chat.Error as exc:
    assert "does not bind" in str(exc)
else:
    raise AssertionError("a distinct valid fresh capture substituted for the manifest-bound capture")
same_observations_a = evidence.current_state_record(source_model)
same_observations_b = evidence.current_state_record(source_model)
assert same_observations_a["stateIdentity"] == same_observations_b["stateIdentity"]
assert same_observations_a["captureId"] != same_observations_b["captureId"]
with __import__("contextlib").suppress(chat.Error):
    chat.current_state_for_handoff(
        Path(publication_root), offline_capture,
        same_observations_a, same_observations_b
    )
    raise AssertionError("distinct valid captures were accepted as the same Lead capture")
with __import__("contextlib").suppress(chat.Error):
    chat.current_state_for_handoff(Path("."), fresh, {**state, "captureId": "capture-mismatch"})
    raise AssertionError("a Lead Current State differing from CURRENT was accepted")
workflow = package["workflow.md"].decode("utf-8")
assert "`accepted-selection.dx.txt`" in workflow and "`acceptedAt`" in workflow
assert "handoff validation only" in workflow and "do not represent Result Acceptance" in workflow
kernel_path = Path("semantic-kernel.dx.txt")
kernel_path.write_bytes(package["semantic-kernel-contracts.dx.txt"])
kernel, _ = chat.dx_parse(kernel_path)
kernel_path.unlink()
assert "repository/docs/contracts/current-state.md" in kernel
assert "repository/docs/contracts/development-intent.md" in kernel
assert "repository/docs/contracts/boundaries.md" in kernel
assert "repository/docs/contracts/collaboration-result.md" in kernel
assert "repository/docs/contracts/result-acceptance.md" in kernel
assert "repository/schemas/current-state.schema.json" in kernel
assert "repository/schemas/authority-set.schema.json" in kernel
PY
printf 'PASS: one-file Lead startup package generated\n'

head=$(git rev-parse HEAD)
cat > selection.json <<EOF
{
  "schemaVersion": "1.0",
  "decision": "START_EXISTING_ISSUE",
  "repository": "example/chat-workflow",
  "evidenceHead": "$head",
  "summary": "Implement the bounded chat workflow.",
  "nextConversation": "SENIOR",
  "details": {
    "issue": {"number": 7, "title": "Implement chat workflow"},
    "work": {"objective": "Complete the validated workflow.", "nonGoals": ["Do not change PR finalization."], "allowedPaths": ["collab-chat.py", "tests"]},
    "pr": {"branch": "feat/conversation-bootstrap", "title": "Implement conversation bootstrap"},
    "verification": {"focusedTests": ["tests/collab-chat-workflow-tests.sh"], "providerSolution": "", "requiredConsumers": []}
  }
}
EOF
cat > decision.md <<'EOF'
# LEAD DECISION

Start the existing issue as one bounded delivery.
EOF
cat > delivery-brief.md <<'EOF'
# Delivery Brief

Implement the validated bounded workflow and run the complete shell test.
EOF
cat > senior-kickstart.md <<'EOF'
# Senior Kickstart

Read the package and implement the complete accepted delivery.
EOF
printf '{"files":["collab-chat.py","tests/collab-chat-workflow-tests.sh"]}\n' > required-evidence.json
python3 - <<'PY'
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ["COLLAB_SOURCE_ROOT"])
from collab.accepted_transition_publication import resolve_current
from collab.boundary_contracts import create_boundary_descriptor, issue_receipt
from collab.development_intent import derive_issue_intent, resolve_authority_set
from collab.obligation_normalization import normalize_obligation_set
from collab.repository_manifest import load_repository_manifest

def identity(name):
    return "sha256:" + hashlib.sha256(name.encode()).hexdigest()

issue = {
    "repository": "example/chat-workflow",
    "number": 7,
    "title": "Implement chat workflow",
    "body": "Implement the bounded chat workflow.",
    "state": "OPEN",
    "labels": [],
    "milestone": None,
}
authority_result = resolve_authority_set(
    repository=issue["repository"],
    repository_root=Path("."),
    manifest_result=load_repository_manifest(Path(".")),
)
assert authority_result.valid
authority = authority_result.value
intent_result = derive_issue_intent(issue, authority_set=authority)
assert intent_result.valid
intent = intent_result.value
obligation_sources = []
obligation_result = normalize_obligation_set(intent, authority, obligation_sources)
assert obligation_result.valid
obligation = obligation_result.value
current = resolve_current(Path(".dx/collab/semantic-publication"))["currentState"]
boundary_result = create_boundary_descriptor(
    responsibility="IMPLEMENT_CANDIDATE",
    scope=["collab-chat.py", "tests"],
    identities={
        "baseline": identity("baseline"),
        "configuration": identity("configuration"),
        "validator": identity("validator"),
        "state": current["stateIdentity"],
        "intent": intent["intentId"],
        "authority": authority["authoritySetId"],
        "obligation": obligation["obligationSetId"],
        "subject": identity("candidate"),
    },
)
assert boundary_result.valid
boundary = boundary_result.value
receipt_result = issue_receipt(
    boundary,
    candidate_identity=boundary["identities"]["subject"],
    mutation_identity=identity("mutation"),
    completion_identity=identity("completion"),
    evidence_identities=[identity("evidence")],
)
assert receipt_result.valid
for name, value in {
    "current-state.json": current,
    "issue-observation.json": issue,
    "development-intent.json": intent,
    "authority-set.json": authority,
    "obligation-source-material.json": obligation_sources,
    "obligation-set.json": obligation,
    "boundary-descriptor.json": boundary,
    "receipts.json": {"receipts": [receipt_result.value]},
}.items():
    Path(name).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
python3 - <<'PY'
import json
from pathlib import Path
import importlib.util
import os

s=importlib.util.spec_from_file_location(
    'c',
    os.path.join(os.environ['COLLAB_SOURCE_ROOT'],'collab-chat.py'),
)
m=importlib.util.module_from_spec(s)
s.loader.exec_module(m)

files={
    name:Path(name).read_bytes()
    for name in (
        'selection.json',
        'decision.md',
        'delivery-brief.md',
        'senior-kickstart.md',
        'required-evidence.json',
        'current-state.json',
        'fresh-current-state-capture.json',
        'issue-observation.json',
        'development-intent.json',
        'authority-set.json',
        'obligation-source-material.json',
        'obligation-set.json',
        'boundary-descriptor.json',
        'receipts.json',
    )
}
source_state=json.loads(files["current-state.json"])
fresh_capture=json.loads(files["fresh-current-state-capture.json"])
files["manifest.json"]=(
    json.dumps({
        "schemaVersion":"1.0",
        "packageType":"LEAD_CHAT_START",
        "compatibilityProfile":"legacy-lead-selection",
        "repository":"example/chat-workflow",
        "evidenceHead":fresh_capture["observations"]["git"]["head"],
        "stateIdentity":source_state["stateIdentity"],
        "captureId":source_state["captureId"],
        "freshCaptureId":fresh_capture["captureId"],
        "stateSource":"accepted-publication",
        "files":sorted(set(files)|{"manifest.json"}),
    },sort_keys=True).encode()+b"\n"
)
Path('lead-selection.dx.txt').write_bytes(m.dx_pack(files,False))
PY
cp "$HERE/collab-state.py" collab-state.py
python3 - <<'PY'
import hashlib, json
from pathlib import Path

root = Path(".dx")
snapshot = {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}
Path("before-handoff.json").write_text(json.dumps(snapshot))
PY
"$HERE/collab-chat-accept.sh" lead-selection.dx.txt --dry-run | grep -q 'VALID: START_EXISTING_ISSUE'
python3 - <<'PY'
import hashlib, json
from pathlib import Path

before = json.loads(Path("before-handoff.json").read_text())
after = {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(".dx").rglob("*") if p.is_file()}
assert after == before
PY
printf 'PASS: selection dry-run validates without acceptance writes\n'
"$HERE/collab-chat-accept.sh" lead-selection.dx.txt >/dev/null
test -s .dx/collab/accepted-selection.dx.txt
cmp lead-selection.dx.txt .dx/collab/accepted-selection.dx.txt
test -s .dx/collab/senior-chat-start.dx.txt
grep -q '^%%FILE path="delivery-brief.md" readonly="true"' .dx/collab/senior-chat-start.dx.txt
python3 - <<'PY'
import importlib.util
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ["COLLAB_SOURCE_ROOT"])
before = json.loads(Path("before-handoff.json").read_text())
after = {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(".dx").rglob("*") if p.is_file()}
assert all(after.get(path) == digest for path, digest in before.items())
added = set(after) - set(before)
expected = {
    ".dx/collab/accepted-selection.dx.txt",
    ".dx/collab/senior-chat-start.dx.txt",
    ".dx/collab/profiles/selection.json",
}
assert expected <= added
runs = added - expected
assert len(runs) == 2
assert any(p.endswith("/run.json") and p.startswith(".dx/collab/runs/") for p in runs)
assert any(p.endswith("/artifacts/000-accepted-selection.dx.txt") and p.startswith(".dx/collab/runs/") for p in runs)
profile_values = json.loads(Path(".dx/collab/profiles/selection.json").read_text())["values"]
assert profile_values["artifact"].replace("\\", "/") == ".dx/collab/accepted-selection.dx.txt"
assert profile_values["acceptedAt"]
published_before = json.loads(Path("published-current-state.json").read_text())
from collab.accepted_transition_publication import resolve_current
published_after = resolve_current(Path(".dx/collab/semantic-publication"))["currentState"]
assert published_after == published_before
assert published_after["acceptedHistory"] == published_before["acceptedHistory"]

spec = importlib.util.spec_from_file_location(
    "chat", os.path.join(os.environ["COLLAB_SOURCE_ROOT"], "collab-chat.py")
)
chat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chat)
package, _ = chat.dx_parse(Path(".dx/collab/senior-chat-start.dx.txt"))
profile = json.loads(package["compatibility-profile.json"])
state = json.loads(package["current-state.json"])
manifest = json.loads(package["manifest.json"])
assert profile["profileId"] == manifest["compatibilityProfile"] == "legacy-senior-implementation"
assert profile["semanticAction"] == "CONTINUE_CANDIDATE"
assert profile["workflowStateAuthority"] == "NONE"
assert state["stateIdentity"] == manifest["stateIdentity"]
assert state["captureId"] == manifest["captureId"]
assert state == published_before
assert json.loads(package["development-intent.json"])["intentId"] == manifest["intentId"]
assert json.loads(package["authority-set.json"])["authoritySetId"] == manifest["authoritySetId"]
assert json.loads(package["boundary-descriptor.json"])["boundaryId"] == manifest["boundaryId"]
assert json.loads(package["obligation-set.json"])["obligationSetId"] == manifest["obligationSetId"]
receipts = json.loads(package["receipts.json"])["receipts"]
assert len(receipts) == 1
assert receipts[0]["boundaryId"] == manifest["boundaryId"]
assert receipts[0]["applicability"] == json.loads(package["boundary-descriptor.json"])["identities"]
assert "result-acceptance.json" not in package and "state-transition.json" not in package
assert "fresh-current-state-capture.json" in package
lead_capture = json.loads(package["lead-current-state-capture.json"])
assert lead_capture["observations"]["hostedState"]["data"]["openIssues"][0]["number"] == 7
assert json.loads(package["issue-observation.json"])["number"] == 7
instructions = package["senior-developer.md"].decode("utf-8")
assert "one `collab-delivery-run.sh` cycle" in instructions
assert "stop before PR creation" in instructions
kernel_path = Path("semantic-kernel.dx.txt")
kernel_path.write_bytes(package["semantic-kernel-contracts.dx.txt"])
kernel, _ = chat.dx_parse(kernel_path)
kernel_path.unlink()
assert "repository/docs/contracts/receipts.md" in kernel
assert "repository/schemas/boundary-descriptor.schema.json" in kernel
assert "repository/schemas/collaboration-result.schema.json" in kernel
assert "repository/schemas/result-acceptance.schema.json" in kernel
PY
printf 'PASS: valid Lead selection generates one-file Senior package\n'

sed -i 's#feat/conversation-bootstrap#feat/issue-7-bootstrap#' selection.json
python3 - <<'PY'
from pathlib import Path
import importlib.util
import os

s=importlib.util.spec_from_file_location(
    'c',
    os.path.join(os.environ['COLLAB_SOURCE_ROOT'],'collab-chat.py'),
)
m=importlib.util.module_from_spec(s)
s.loader.exec_module(m)
files={
    name:Path(name).read_bytes()
    for name in (
        'selection.json',
        'decision.md',
        'delivery-brief.md',
        'senior-kickstart.md',
        'required-evidence.json',
    )
}
Path('bad-selection.dx.txt').write_bytes(m.dx_pack(files,False))
PY
if "$HERE/collab-chat-accept.sh" bad-selection.dx.txt --dry-run > bad-selection.out 2>&1; then
  printf 'FAIL: branch names containing issue numbers were accepted\n' >&2
  exit 1
fi
grep -q 'without an issue number' bad-selection.out
before=$(find .dx -type f -print0 | sort -z | xargs -0 sha256sum)
if "$HERE/collab-chat-accept.sh" bad-selection.dx.txt > bad-selection.out 2>&1; then
  printf 'FAIL: invalid selection was persisted\n' >&2
  exit 1
fi
grep -q 'without an issue number' bad-selection.out
after=$(find .dx -type f -print0 | sort -z | xargs -0 sha256sum)
[[ $before == "$after" ]]
printf 'PASS: branch names containing issue numbers are rejected\n'

python3 - <<'PY'
import importlib.util
import json
import os
from pathlib import Path

s=importlib.util.spec_from_file_location('c',os.path.join(os.environ['COLLAB_SOURCE_ROOT'],'collab-chat.py'))
m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
files,_=m.dx_parse(Path('lead-selection.dx.txt'))
receipts=json.loads(files['receipts.json'])
receipts['receipts'][0]['applicability']['state']='sha256:'+'0'*64
files['receipts.json']=json.dumps(receipts,sort_keys=True).encode()
Path('stale-receipt.dx.txt').write_bytes(m.dx_pack(files,False))
legacy={key:files[key] for key in ('selection.json','decision.md','delivery-brief.md','senior-kickstart.md','required-evidence.json')}
Path('missing-semantic-inputs.dx.txt').write_bytes(m.dx_pack(legacy,False))
PY
before=$(find .dx -type f -print0 | sort -z | xargs -0 sha256sum)
if "$HERE/collab-chat-accept.sh" stale-receipt.dx.txt --dry-run > stale-receipt.out 2>&1; then
  printf 'FAIL: inapplicable receipt continued to Senior\n' >&2
  exit 1
fi
grep -q 'not bound to the pending boundary identities' stale-receipt.out
"$HERE/collab-chat-accept.sh" missing-semantic-inputs.dx.txt --dry-run > missing-semantic-inputs.out
grep -q 'VALID: START_EXISTING_ISSUE' missing-semantic-inputs.out
if "$HERE/collab-chat-accept.sh" stale-receipt.dx.txt > stale-receipt.out 2>&1; then
  printf 'FAIL: inapplicable receipt was persisted\n' >&2
  exit 1
fi
grep -q 'not bound to the pending boundary identities' stale-receipt.out
after=$(find .dx -type f -print0 | sort -z | xargs -0 sha256sum)
[[ $before == "$after" ]]
"$HERE/collab-chat-accept.sh" missing-semantic-inputs.dx.txt > missing-semantic-inputs.out
grep -q 'SENIOR CHAT READY' missing-semantic-inputs.out
cmp missing-semantic-inputs.dx.txt .dx/collab/accepted-selection.dx.txt
python3 - <<'PY'
import json
import os
import sys
import importlib.util
from pathlib import Path

sys.path.insert(0, os.environ["COLLAB_SOURCE_ROOT"])
from collab.accepted_transition_publication import resolve_current
spec=importlib.util.spec_from_file_location("chat", os.path.join(os.environ["COLLAB_SOURCE_ROOT"], "collab-chat.py"))
chat=importlib.util.module_from_spec(spec)
spec.loader.exec_module(chat)

published = json.loads(Path("published-current-state.json").read_text())
current = resolve_current(Path(".dx/collab/semantic-publication"))["currentState"]
assert current == published
assert current["acceptedHistory"] == published["acceptedHistory"]

senior, _ = chat.dx_parse(Path(".dx/collab/senior-chat-start.dx.txt"))
assert set(senior) == {
    "manifest.json",
    "kickstart.md",
    "senior-developer.md",
    "delivery-brief.md",
    "selection.json",
    "repository-state.json",
    "repository-evidence.dx.txt",
    "collaboration-contract.dx.txt",
}
manifest = json.loads(senior["manifest.json"])
assert manifest["packageType"] == "SENIOR_CHAT_START"
assert not any(key in manifest for key in (
    "stateIdentity", "captureId", "stateSource", "boundaryId", "intentId",
    "authoritySetId", "obligationSetId",
))
for name in ("compatibility-profile.json", "current-state.json",
             "fresh-current-state-capture.json", "lead-current-state-capture.json",
             "semantic-kernel-contracts.dx.txt", "issue-observation.json",
             "development-intent.json", "authority-set.json",
             "obligation-source-material.json", "obligation-set.json",
             "boundary-descriptor.json", "receipts.json"):
    assert name not in senior
senior_text = senior["senior-developer.md"].decode("utf-8")
assert "AuthoritySet" not in senior_text
assert "Result Acceptance" not in senior_text
assert "Current State" not in senior_text
assert not any(token in senior_text.upper() for token in ("TODO", "TBD", "FIXME"))
PY
printf 'PASS: stale receipts reject; legacy-only handoff generates a baseline-style Senior package without semantic fabrication\n'

"$HERE/collab-chat-start.sh" --repo example/chat-workflow --no-github --include README.md --out .dx/collab/included.dx.txt >/dev/null
python3 - <<'PY'
from pathlib import Path
import importlib.util
import os

s=importlib.util.spec_from_file_location(
    'c',
    os.path.join(os.environ['COLLAB_SOURCE_ROOT'],'collab-chat.py'),
)
m=importlib.util.module_from_spec(s)
s.loader.exec_module(m)
outer,_=m.dx_parse(Path('.dx/collab/included.dx.txt'))
inner=Path('inner.dx.txt'); inner.write_bytes(outer['repository-evidence.dx.txt'])
files,_=m.dx_parse(inner); inner.unlink()
assert set(files)=={'repository/README.md'}, set(files)
PY
printf 'PASS: include paths restrict repository evidence deterministically\n'

sed -i 's#feat/issue-7-bootstrap#feat/conversation-bootstrap#' selection.json
printf '{"files":"not-an-array"}\n' > required-evidence.json
python3 - <<'PY'
from pathlib import Path
import importlib.util
import os

s=importlib.util.spec_from_file_location(
    'c',
    os.path.join(os.environ['COLLAB_SOURCE_ROOT'],'collab-chat.py'),
)
m=importlib.util.module_from_spec(s)
s.loader.exec_module(m)
files={n:Path(n).read_bytes() for n in ('selection.json','decision.md','delivery-brief.md','senior-kickstart.md','required-evidence.json','current-state.json','fresh-current-state-capture.json','issue-observation.json','development-intent.json','authority-set.json','obligation-source-material.json','obligation-set.json','boundary-descriptor.json','receipts.json')}
Path('bad-evidence.dx.txt').write_bytes(m.dx_pack(files,False))
PY
if "$HERE/collab-chat-accept.sh" bad-evidence.dx.txt --dry-run > bad-evidence.out 2>&1; then
  printf 'FAIL: malformed required-evidence contract was accepted\n' >&2
  exit 1
fi
grep -q 'required-evidence.files must be an array of non-empty strings' bad-evidence.out
printf 'PASS: malformed required-evidence contract is rejected\n'

cat > selection.json <<EOF
{
  "schemaVersion":"1.0",
  "decision":"USER_DECISION_REQUIRED",
  "repository":"example/chat-workflow",
  "evidenceHead":"$head",
  "summary":"Resolve one product choice.",
  "nextConversation":"NONE",
  "details":{
    "question":"Which compatibility policy applies?",
    "whyUnresolved":"Two accepted alternatives have no precedence rule.",
    "options":[
      {"name":"Strict","consequences":["Reject mismatches."]},
      {"name":"Bridge","consequences":["Maintain an adapter."]}
    ],
    "recommendation":"Use strict compatibility."
  }
}
EOF
python3 - <<'PY'
from pathlib import Path
import importlib.util
import os

s=importlib.util.spec_from_file_location(
    'c',
    os.path.join(os.environ['COLLAB_SOURCE_ROOT'],'collab-chat.py'),
)
m=importlib.util.module_from_spec(s)
s.loader.exec_module(m)
Path('user-decision.dx.txt').write_bytes(m.dx_pack({'selection.json':Path('selection.json').read_bytes(),'decision.md':b'# LEAD DECISION\n\nA product choice is required.\n'},False))
PY
"$HERE/collab-chat-accept.sh" user-decision.dx.txt --dry-run | grep -q 'VALID: USER_DECISION_REQUIRED'
printf 'PASS: user decision requires no artificial planning-change file\n'