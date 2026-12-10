#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
case "${1:-}" in
  ""|--betaflight)
    owner=betaflight
    key=betaflight
    rev=49e18cac31e657f9bdb1ecccc32bd401803f66f6
    digest=0d57f8dcb53dbb33d7a69974f8032819cc29b88fe999b9edbb2701c1dcb96321
    ;;
  --inav)
    owner=iNavFlight
    key=inav
    rev=cf74006cba156b0589fb948643759be88bf2f6e7
    digest=3224898014e3b15583b169f6fe7ee5e785cf5422cd04dcedd8773665cf17fe7d
    ;;
  *) echo "Usage: bash install-parsers.sh [--betaflight|--inav]" >&2; exit 2 ;;
esac
dst=".tools/$key"
if [[ -f "$dst/.source-revision" && "$(cat "$dst/.source-revision")" == "$rev" && -x "$dst/obj/blackbox_decode" ]]; then
  printf '%s\n' "$dst/obj/blackbox_decode"; exit 0
fi
if [[ -e "$dst" ]]; then printf 'Existing parser directory not replaced: %s\n' "$dst" >&2; exit 1; fi
for cmd in curl tar make python3 cc; do command -v "$cmd" >/dev/null || { printf 'Missing dependency: %s\n' "$cmd" >&2; exit 1; }; done
mkdir -p .tools
stage=$(mktemp -d .tools/.parser-stage.XXXXXX)
trap 'rm -rf -- "$stage"' EXIT
curl -fsSL --retry 2 --connect-timeout 10 --max-time 60 "https://codeload.github.com/$owner/blackbox-tools/tar.gz/$rev" -o "$stage/source.tar.gz"
python3 - "$stage/source.tar.gz" "$digest" <<'PY2'
import hashlib,sys
with open(sys.argv[1],"rb") as f:
    actual=hashlib.sha256(f.read()).hexdigest()
if actual != sys.argv[2]:
    raise SystemExit("Archive checksum mismatch; expected %s, got %s" % (sys.argv[2],actual))
PY2
mkdir "$stage/code"
tar -xzf "$stage/source.tar.gz" --strip-components=1 -C "$stage/code"
make -C "$stage/code" obj/blackbox_decode
printf '%s\n' "$rev" > "$stage/code/.source-revision"
mv "$stage/code" "$dst"
printf '\nDecoder: %s\n' "$dst/obj/blackbox_decode"
