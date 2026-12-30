#!/usr/bin/env bash
set -Eeuo pipefail
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
cp "$HERE/collab-dx-pack.py" "$HERE/dx.py" "$TMP/"; cd "$TMP"
cp -R "$HERE/collab" "$TMP/"
pass(){ printf 'PASS: %s\n' "$1"; }
printf '\357\273\277text\n' > bom.txt
python3 collab-dx-pack.py --out x.dx.txt --path bom.txt >/dev/null
grep -q 'path="bom.txt" encoding="base64"' x.dx.txt
python3 dx.py unpack x.dx.txt bom-out --quiet
cmp -s bom.txt bom-out/bom.txt
pass bom-preserved-as-base64
printf 'line one\nline two\n' > lf.txt; python3 collab-dx-pack.py --out lf.dx.txt --path lf.txt >/dev/null; grep -q '^line one$' lf.dx.txt; grep -q '^line two$' lf.dx.txt; pass canonical-lf-emitted
: > empty.txt; python3 collab-dx-pack.py --out empty.dx.txt --path empty.txt >/dev/null; grep -q '^%%FILE path="empty.txt"$' empty.dx.txt; pass empty-file-supported
printf 'delete me\n' > deleted.txt; rm deleted.txt; ! python3 collab-dx-pack.py --out deleted.dx.txt --path deleted.txt >/dev/null 2>&1; pass deletion-rejected
printf 'quote\n' > 'bad"name'; ! python3 collab-dx-pack.py --out bad.dx.txt --path 'bad"name' >/dev/null 2>&1; pass unrepresentable-path-rejected
mkdir repo; cd repo; git init -q; git config user.name Test; git config user.email test@example.invalid; printf 'base\n' > gone.txt; git add gone.txt; git commit -qm init; rm gone.txt; ! python3 ../collab-dx-pack.py --out gone.dx.txt --from-git >/dev/null 2>&1; pass git-deletion-fails-closed
