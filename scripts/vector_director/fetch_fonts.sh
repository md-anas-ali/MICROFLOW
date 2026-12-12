#!/bin/sh
# Install the 3 fonts MicroFlow's vector renderer needs, ONCE, into a permanent
# directory (default /usr/share/fonts/custom). Used by the Dockerfile at image
# build time and by .github/workflows/render-video.yml, so both environments
# are identical and a render never waits on a font download.
#
#   sh fetch_fonts.sh [DEST_DIR]
#
# Fails loudly (non-zero) if any font cannot be fetched or is not a real
# TrueType file -- a broken font must break the BUILD, not a 3 AM render.
set -eu

DEST="${1:-/usr/share/fonts/custom}"
mkdir -p "$DEST"

get() { # get <url> <outfile>
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --retry 3 --connect-timeout 15 -o "$2" "$1"
  else
    wget -q -T 20 -O "$2" "$1"
  fi
}

valid_ttf() { # real TrueType/OpenType header + sane size
  [ "$(wc -c < "$1")" -gt 50000 ] || return 1
  case "$(head -c 4 "$1" | od -An -tx1 | tr -d ' \n')" in
    00010000|74727565|4f54544f) return 0 ;;
  esac
  return 1
}

fetch() { # fetch <filename> <url>...
  name="$1"; shift
  [ -s "$DEST/$name" ] && valid_ttf "$DEST/$name" && { echo "font ok (cached): $name"; return 0; }
  for url in "$@"; do
    [ -n "$url" ] || continue
    if get "$url" "$DEST/$name.tmp" 2>/dev/null && valid_ttf "$DEST/$name.tmp"; then
      mv "$DEST/$name.tmp" "$DEST/$name"
      echo "font ok: $name  <- $url"
      return 0
    fi
    rm -f "$DEST/$name.tmp"
  done
  echo "ERROR: could not fetch $name from any mirror" >&2
  return 1
}

fetch NotoSansBengali-Bold.ttf \
  "${MICROFLOW_NOTO_BOLD_URL:-}" \
  "https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSansBengali/full/ttf/NotoSansBengali-Bold.ttf" \
  "https://cdn.jsdelivr.net/gh/notofonts/notofonts.github.io@main/fonts/NotoSansBengali/full/ttf/NotoSansBengali-Bold.ttf" \
  "https://github.com/notofonts/bengali/raw/main/fonts/NotoSansBengali/full/ttf/NotoSansBengali-Bold.ttf"

fetch HindSiliguri-Bold.ttf \
  "${MICROFLOW_HIND_BOLD_URL:-}" \
  "https://github.com/google/fonts/raw/main/ofl/hindsiliguri/HindSiliguri-Bold.ttf" \
  "https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/hindsiliguri/HindSiliguri-Bold.ttf"

# DejaVu ships as an OS package everywhere we run (Alpine ttf-dejavu,
# Debian/Ubuntu fonts-dejavu-core): copy it instead of downloading.
if ! { [ -s "$DEST/DejaVuSans-Bold.ttf" ] && valid_ttf "$DEST/DejaVuSans-Bold.ttf"; }; then
  for p in /usr/share/fonts/dejavu/DejaVuSans-Bold.ttf \
           /usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf \
           /usr/share/fonts/TTF/DejaVuSans-Bold.ttf; do
    if [ -s "$p" ]; then cp "$p" "$DEST/DejaVuSans-Bold.ttf"; echo "font ok: DejaVuSans-Bold.ttf <- $p"; break; fi
  done
fi
[ -s "$DEST/DejaVuSans-Bold.ttf" ] || { echo "ERROR: DejaVuSans-Bold.ttf not found (install ttf-dejavu / fonts-dejavu-core)" >&2; exit 1; }

chmod 0644 "$DEST"/*.ttf
