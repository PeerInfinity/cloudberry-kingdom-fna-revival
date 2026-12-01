#!/usr/bin/env bash
# build_engine_only_shaders.sh — Recompiles engine-only-shaders/src/*.fx into engine-only-shaders/fxb/*.fxb.
#
# Usage:  scripts/build_engine_only_shaders.sh [--fxc <fxc.exe>] [--check]
#
#   (default)  under WSL: Windows' own d3dcompiler_47.dll through a Windows Python (py.exe + scripts/fxc_lite.py)
#   --fxc      fxc.exe from a Windows SDK instead (run under WSL or Windows bash)
#   --check    compile into a temporary directory and compare with the committed .fxb files; change nothing
#
# Only needed after editing a shader: the compiled files are committed, so building the game needs no compiler.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/../engine-only-shaders/src" DST="$HERE/../engine-only-shaders/fxb"
FXC="" CHECK=0
while [ $# -gt 0 ]; do
  case "$1" in
    --fxc) FXC="$2"; shift 2 ;;
    --check) CHECK=1; shift ;;
    *) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
done
command -v wslpath > /dev/null || { echo "needs WSL (wslpath) to reach a Windows compiler" >&2; exit 1; }
[ -n "$FXC" ] || command -v py.exe > /dev/null || { echo "no py.exe (a Windows Python) and no --fxc" >&2; exit 1; }
OUT="$DST"; [ $CHECK -eq 1 ] && { OUT="$(mktemp -d)"; trap 'rm -rf "$OUT"' EXIT; }
n=0
for fx in "$SRC"/*.fx; do
  base="$(basename "$fx" .fx)"
  if [ -n "$FXC" ]; then
    (cd "$SRC" && "$FXC" /nologo /T fx_2_0 /Fo "$(wslpath -w "$OUT")\\$base.fxb" "$base.fx" > /dev/null)
  else
    py.exe "$(wslpath -w "$HERE/fxc_lite.py")" "$(wslpath -w "$fx")" "$(wslpath -w "$OUT")\\$base.fxb" 2> /dev/null
  fi
  n=$((n + 1))
done
if [ $CHECK -eq 1 ]; then
  diff -rq "$OUT" "$DST" && echo "$n shaders: the committed .fxb files are what the sources compile to"
else
  echo "$n shaders compiled into $DST"
fi
