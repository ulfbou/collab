#!/usr/bin/env bash
set -Eeuo pipefail

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

mkdir -p "$TMP/input" "$TMP/lead" "$TMP/senior"
printf '# Role instructions\nKeep the legacy return interface.\n' > "$TMP/input/instructions.md"
printf '%%DX v2.0.0\n' > "$TMP/input/collab.dx.txt"
printf 'repository evidence\n' > "$TMP/input/repo-data.txt"
printf 'GitHub evidence\n' > "$TMP/input/github-data.txt"
printf '# Lead brief\nContinue the bounded candidate.\n' > "$TMP/input/lead-brief.md"

for role in lead senior; do
  args=(
    --role "$role"
    --instructions "$TMP/input/instructions.md"
    --collab "$TMP/input/collab.dx.txt"
    --repo-data "$TMP/input/repo-data.txt"
    --github-data "$TMP/input/github-data.txt"
    --out-dir "$TMP/$role"
  )
  if [[ $role == senior ]]; then
    args+=(--lead-brief "$TMP/input/lead-brief.md")
  fi
  bash "$HERE/collab-chat-kickstart.sh" "${args[@]}" >/dev/null
done

python3 - "$HERE" "$TMP" <<'PY'
import importlib.util
import json
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
tmp = Path(sys.argv[2])
sys.path.insert(0, str(root))
import dx

expected = {
    "lead": ("legacy-lead-selection", "SELECT_INCREMENT"),
    "senior": ("legacy-senior-implementation", "CONTINUE_CANDIDATE"),
}
for role, (profile_id, action) in expected.items():
    bootstrap = (tmp / role / f"{role}-chat-bootstrap.md").read_text(
        encoding="utf-8"
    )
    assert profile_id in bootstrap
    assert action in bootstrap
    assert "workflow state, authority, acceptance, or the pending boundary" in bootstrap
    assert "Keep the legacy return interface." in bootstrap
    profile_match = re.search(
        r"## Compatibility profile manifest\n\n```json\n(.*?)\n```",
        bootstrap,
        re.DOTALL,
    )
    assert profile_match
    profile = json.loads(profile_match.group(1))
    assert profile["profileId"] == profile_id
    assert profile["semanticAction"] == action
    assert profile["workflowStateAuthority"] == "NONE"

    package_match = re.search(
        r"## Semantic-kernel contracts and schemas\n\n.*?````text\n(%%DX v2\.0\.0.*?\n%%END)\n\n````",
        bootstrap,
        re.DOTALL,
    )
    assert package_match, repr(bootstrap[bootstrap.index("## Semantic-kernel contracts and schemas"):][:240])
    _, files, readonly, _ = dx.parse_bytes(package_match.group(1).encode())
    assert readonly and all(readonly.values())
    assert "repository/docs/contracts/current-state.md" in files
    assert "repository/docs/contracts/development-intent.md" in files
    assert "repository/schemas/boundary-descriptor.schema.json" in files
    assert "repository/schemas/collaboration-result.schema.json" in files
    assert "repository/schemas/result-acceptance.schema.json" in files
print("PASS: Lead and Senior kickstarts use semantic-kernel compatibility profiles")
PY
