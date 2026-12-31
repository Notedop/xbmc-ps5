#!/usr/bin/env bash
# Build pacbrew packages in upstream's ci-libs.sh order, from a given package
# (through an optional last one). ci-libs.sh has no resume of its own: after
# any failure it starts over from the SDK.
#
#   pacbrew.sh kodi                  Kodi's manifest-listed package set
#   pacbrew.sh sdk                   everything (manual full-repository build)
#   pacbrew.sh miniupnpc             resume: miniupnpc through the end
#   pacbrew.sh glu glew              a range: glu through glew only
#   SKIP="glu glew llvm mesa love"   packages to leave out (Kodi needs none of
#          pacbrew's GL stack - ps5-opengl builds its own compiler and Mesa;
#          upstream also lists glu/glew before the mesa they depend on)
#   REUSE=1 pacbrew.sh <package>     install the package's already-built
#          .pkg.tar.gz instead of rebuilding it (e.g. llvm built fine but the
#          `sudo pacman -U` step failed) - later packages are built as usual.
#
# The payload SDK is owned by Kodi's SDK recipe, not pacbrew's moving SDK recipe.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
WORK="${WORK:-$ROOT/build/ps5-external}"
REPO="$WORK/pacbrew-repo"
START="${1:?usage: $0 kodi|<first-package> [last-package]}"
END="${2:-}"
SKIP="sdk ${SKIP:-}"
export MAKEFLAGS="${MAKEFLAGS:--j$(nproc)}"
# Upstream source archives contain UTF-8 filenames, even on minimal C-locale hosts.
export LC_ALL=C.UTF-8
cd "$REPO"

# The ordered package list, pulled out of ci-libs.sh itself (comments dropped).
PKGS=$(sed -n '/^PKGS=(/,/^ *)/p' ci-libs.sh | sed -e 's/^PKGS=(//' -e 's/#.*//' -e 's/)//' | tr -s ' \n' '\n' | sed '/^$/d')

if [ "$START" = kodi ]; then
  REQUIRED="$(python3 - "$ROOT/tools/ps5/dependency-manifest.json" <<'PY'
import json
import sys

with open(sys.argv[1]) as stream:
    dependency = next(item for item in json.load(stream)["dependencies"]
                      if item["name"] == "pacbrew-repo")
packages = dependency["packages"]
if not isinstance(packages, list) or not packages or any(
        not isinstance(name, str) or not name or any(c.isspace() for c in name)
        for name in packages):
    sys.exit("Pacbrew: manifest must list nonempty package names")
print(" ".join(packages))
PY
  )" || exit $?
  for PKG in $REQUIRED; do
    if ! grep -Fxq -- "$PKG" <<< "$PKGS"; then
      echo "!! Required Kodi package '$PKG' is not in ci-libs.sh" >&2
      exit 1
    fi
  done
  SELECTED=()
  for PKG in $PKGS; do
    case " $REQUIRED " in *" $PKG "*) SELECTED+=("$PKG");; esac
  done
  PKGS="${SELECTED[*]}"
  START="${SELECTED[0]}"
fi

# Every package ends in an elevated pacman installation.
sudo -v
( while kill -0 "$$" 2>/dev/null; do sudo -n true 2>/dev/null; sleep 60; done ) >/dev/null 2>&1 &
SUDO_KEEPALIVE=$!
trap 'kill "$SUDO_KEEPALIVE" 2>/dev/null' EXIT

FOUND=0
for PKG in $PKGS; do
  [ "$PKG" = "$START" ] && FOUND=1
  [ "$FOUND" -eq 1 ] || continue
  case " $SKIP " in *" $PKG "*) echo "==> $PKG (skipped)"; [ "$PKG" = "$END" ] && break; continue;; esac
  echo "==> $PKG"
  if [ "$PKG" = "$START" ] && [ "${REUSE:-0}" = 1 ] && ls "$PKG"/ps5-payload-*.pkg.tar.gz >/dev/null 2>&1; then
    echo "    reusing already-built package"
    ( cd "$PKG" && sudo pacman --config "$REPO/pacman.conf" --noconfirm -U ./ps5-payload-*.pkg.tar.gz ) \
      || { echo "!! installing $PKG failed"; exit 1; }
    continue
  fi
  ( cd "$PKG" && rm -f ./*.pkg.tar.gz && rm -rf src pkg && makepkg -c -f -C \
      && sudo pacman --config "$REPO/pacman.conf" --noconfirm -U ./ps5-payload-*.pkg.tar.gz ) \
    || { echo "!! $PKG failed; fix and re-run: $0 $PKG${END:+ $END}   (REUSE=1 if only the install step failed)"; exit 1; }
  [ "$PKG" = "$END" ] && break
done
[ "$FOUND" -eq 1 ] || { echo "'$START' is not in ci-libs.sh's package list"; exit 1; }
echo "==> pacbrew done${SKIP:+ (skipped: $SKIP)}"
