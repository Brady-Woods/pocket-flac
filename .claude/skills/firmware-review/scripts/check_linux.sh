#!/usr/bin/env bash
# Builds and checks the firmware on Linux, in a copy, without touching the repo.
# Usage: check_linux.sh <workdir>     (reused between runs; holds the toolchain)
set -euo pipefail

[ $# -eq 1 ] || { echo "usage: $0 <workdir>" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(git -C "$HERE" rev-parse --show-toplevel)"
mkdir -p "$1"; WORK="$(cd "$1" && pwd)"
case "$WORK/" in "$REPO"/*) echo "workdir must be outside the repo" >&2; exit 2 ;; esac

VER=15.2.0-1
NAME="xpack-riscv-none-elf-gcc-$VER"
TC="$WORK/$NAME/bin"
if [ ! -x "$TC/riscv-none-elf-gcc" ]; then
    case "$(uname -m)" in x86_64) A=x64 ;; aarch64) A=arm64 ;; *) echo "no toolchain for $(uname -m)" >&2; exit 2 ;; esac
    curl -fsSL -o "$WORK/tc.tgz" \
      "https://github.com/xpack-dev-tools/riscv-none-elf-gcc-xpack/releases/download/v$VER/$NAME-linux-$A.tar.gz"
    tar xzf "$WORK/tc.tgz" -C "$WORK"; rm "$WORK/tc.tgz"
fi

B="$WORK/build"
rm -rf "$B"; mkdir -p "$B"
# Tracked and new files as they are on disk, so uncommitted work is what gets checked.
(cd "$REPO" && git ls-files -z --cached --others --exclude-standard \
    | while IFS= read -r -d '' f; do [ ! -e "$f" ] || printf '%s\0' "$f"; done \
    | tar --null -T - -cf -) | tar xf - -C "$B"

# build.sh and the host checks name the tools with .exe; give them wrappers.
T="$B/toolchain/$NAME/bin"; mkdir -p "$T"
for f in "$TC"/riscv-none-elf-*; do
    printf '#!/bin/sh\nexec "%s" "$@"\n' "$f" > "$T/$(basename "$f").exe"
done
chmod +x "$T"/*.exe
sed -e "s|C:/Projects/HarpMudd.mp3player|$B|" -e 's/^python -c/python3 -c/' \
    "$REPO/fw/build.sh" > "$WORK/build_linux.sh"

ROM="$B/dist/Assets/mp3player/common/mp3player.rom"
cp "$ROM" "$WORK/shipped.rom"
rc=0

echo "== release build"
EXTRA_CFLAGS="-DAPP_RELEASE=1" bash "$WORK/build_linux.sh" || exit 1
if cmp -s "$WORK/shipped.rom" "$ROM"; then echo "ROM: identical to dist/"
else echo "ROM: DIFFERS from dist/"; rc=1; fi

echo "== warnings and stack"
C="$WORK/ci"; rm -rf "$C"; mkdir -p "$C"; H="$B/third_party/libhelix-mp3"
for f in "$B"/fw/{player,flac,alloc,sysio}.c "$B"/third_party/picojpeg/picojpeg.c \
         "$B"/third_party/qrcodegen/qrcodegen.c "$H"/*.c "$H"/real/*.c; do
    W=-w; case "$f" in "$B"/fw/*) W="-Wall -Wextra" ;; esac
    "$TC/riscv-none-elf-gcc" -march=rv32im -mabi=ilp32 -mno-relax -Os -ffreestanding -DNDEBUG \
        -DAPP_RELEASE=1 $W -fcallgraph-info=su -I"$H/pub" -I"$H/real" -I"$B/third_party/picojpeg" \
        -I"$B/third_party/qrcodegen" -c "$f" -o "$C/$(basename "$f" .c).o" 2>&1 \
        | grep 'warning:' | sed "s|$B/||" || true
done
python3 "$HERE/stack_depth.py" "$C"

echo "== host checks"
cd "$B"
for t in edge extinf hash lrc resume text toc trunc uslt vbr wrap; do
    if timeout 300 python3 "tools/host/${t}_check.py" > "$WORK/$t.log" 2>&1; then echo "PASS $t"
    else echo "FAIL $t  ($WORK/$t.log)"; rc=1; fi
done
if python3 sim/test_m3u_parse.py > "$WORK/m3u.log" 2>&1; then echo "PASS m3u"
else echo "FAIL m3u  ($WORK/m3u.log)"; rc=1; fi
exit $rc
