#!/usr/bin/env bash
# build_wasm_zip.sh — Builds the engine-only browser game from your copy of Pwnee's source into ONE zip,
# for the loader page (loader/): drop the zip there and play. The zip is the game's compiled code: keep it to yourself.
#
# Usage:  scripts/build_wasm_zip.sh <pwnee> <out.zip> [--original-shaders [--shaders <dir> | --fxc <fxc.exe>]]
#                                                      [--work <dir>] [--debug-log]
#
#   <pwnee>      a clone of PwneeStudios/Cloudberry-Kingdom, its GitHub "Download ZIP", or an extracted copy
#   <out.zip>    the build to drop on the loader page (about 7.5 MB)
#   Shaders: by default this repository's own engine-only set (engine-only-shaders/fxb, committed compiled), so no
#   shader compiler is needed. --original-shaders uses the game's own 17 .fx instead, compiled by:
#     --shaders  a directory of the 17 compiled .fxb files, or
#     --fxc      this fxc.exe (Windows SDK), or
#     (neither)  under WSL, Windows' own d3dcompiler_47.dll through a Windows Python (py.exe + scripts/fxc_lite.py),
#                byte-identical to fxc.exe.
#   --work       where to put the patched tree and the site (default: a temporary directory, removed afterwards)
#   --debug-log  keep the game's own log lines (build.sh --debug-log)
#
# Needs: python3, git, curl, the .NET 9 SDK with the wasm-tools workload (build/ci/workload-rollback.json in the
# patched tree pins the version CI uses: dotnet workload install wasm-tools --from-rollback-file <it>).
# Takes about 5-7 minutes (the AOT compile).
set -euo pipefail
export LC_ALL=C
usage() { sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
[ $# -ge 2 ] || usage
PWNEE="$1" OUT="$2"; shift 2
SHADERS="" FXC="" WORK="" DEBUG_LOG=() ORIGINAL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --shaders) SHADERS="$(cd "$2" && pwd)"; shift 2 ;;
    --fxc) FXC="$2"; shift 2 ;;
    --work) WORK="$2"; shift 2 ;;
    --debug-log) DEBUG_LOG=(--debug-log); shift ;;
    --original-shaders) ORIGINAL=1; shift ;;
    *) usage ;;
  esac
done
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$(cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")"
if [ -z "$WORK" ]; then WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT; else mkdir -p "$WORK"; WORK="$(cd "$WORK" && pwd)"; fi
TREE="$WORK/tree" SITE="$WORK/site"
step() { echo "== $* ($(date +%H:%M:%S))"; }

step "patch: $PWNEE -> $TREE"
apply_args=("$PWNEE" "$TREE" --fetch-fna --force)
[ $ORIGINAL -eq 1 ] && [ -n "$SHADERS" ] && apply_args+=(--shaders "$SHADERS")
python3 "$HERE/wasm_patches.py" apply "${apply_args[@]}"

build_args=(--out "$SITE" "${DEBUG_LOG[@]}")
if [ $ORIGINAL -eq 0 ]; then
  [ -z "$SHADERS$FXC" ] || { echo "--shaders and --fxc go with --original-shaders" >&2; exit 2; }
  own="$(cd "$HERE/../engine-only-shaders/fxb" && pwd)"
  echo "== shaders: this repository's engine-only set ($own, $(ls "$own"/*.fxb | wc -l) files)"
  build_args+=(--shaders "$own")
elif [ -n "$SHADERS" ]; then
  build_args+=(--shaders "$TREE/Game/ContentPC/Shaders")
elif [ -n "$FXC" ]; then
  build_args+=(--fxc "$FXC")
elif command -v py.exe > /dev/null && command -v wslpath > /dev/null; then
  step "shaders: Windows' d3dcompiler_47.dll (py.exe + fxc_lite.py)"
  dir="$TREE/Game/ContentPC/Shaders" n=0
  for fx in "$dir"/*.fx; do
    base="$(basename "$fx" .fx)"
    [ "$base" = RootEffect ] && continue   # include-only
    py.exe "$(wslpath -w "$HERE/fxc_lite.py")" "$(wslpath -w "$fx")" "$(wslpath -w "$dir")\\$base.fxb" 2> /dev/null \
      || { echo "shader failed: $base.fx" >&2; exit 1; }
    n=$((n + 1))
  done
  # Compare with the sha256 the series records for the wasm repository's shaders (a difference still builds).
  python3 - "$HERE/../patches/wasm/series" "$TREE" <<'PY'
import hashlib, os, sys
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1]) if l.startswith("derived\t")]
same = sum(1 for _, p, sha, *_ in rows if os.path.exists(os.path.join(sys.argv[2], p))
           and hashlib.sha256(open(os.path.join(sys.argv[2], p), "rb").read()).hexdigest() == sha)
print(f"  {same}/{len(rows)} shaders byte-identical to the wasm repository's")
PY
  build_args+=(--shaders "$dir")
else
  echo "No shader compiler: pass --shaders <dir of .fxb> or --fxc <fxc.exe> (or run under WSL, where Windows' own" >&2
  echo "d3dcompiler_47.dll is used through py.exe)." >&2
  exit 1
fi

wasm=$(sed -n 's/^# source\t[^\t]*\t\([0-9a-f]\{7\}\).*/\1/p' "$HERE/../patches/wasm/series")
suffix=-local; if [ $ORIGINAL -eq 1 ]; then suffix=-local-origshaders; fi
build_args+=(--build-id "$wasm$suffix")
step "build (AOT): $TREE/build/build.sh ${build_args[*]}"
"$TREE/build/build.sh" "${build_args[@]}"

step "pack: $SITE -> $OUT"
python3 - "$SITE" "$OUT" <<'PY'
import os, sys, zipfile
site, out = sys.argv[1], sys.argv[2]
tmp = out + ".part"
with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for root, dirs, files in os.walk(site):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(root, f)
            rel = os.path.relpath(p, site).replace(os.sep, "/")
            info = zipfile.ZipInfo(rel, date_time=(2000, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(p, "rb") as fh:
                z.writestr(info, fh.read(), compresslevel=9)
os.replace(tmp, out)
n = len(zipfile.ZipFile(out).namelist())
print(f"  {n} files, {os.path.getsize(out) / 1048576:.1f} MB")
PY
echo
echo "Done: $OUT. Open the loader page and drop it there (it stays in that browser; nothing is uploaded)."
