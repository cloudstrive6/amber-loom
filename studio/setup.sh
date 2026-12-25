#!/usr/bin/env bash
# Tools for the jobs, pinned. Usage: setup.sh base | blender | media | science | claude
set -euo pipefail
BLENDER_SHA=EYi5XMEjIcdwtjGTn3wloJaRC2+ISpkL+cD2LVKziuw=    # sha256, base64
BLENDER=Blender4.5/blender-4.5.0-linux-x64.tar.xz
CLAUDE_SHA512=y3pQEBNAePKR6PDXqF7qRw1nP7CokRVdrDu4yfCncD3nI8wNwOSMBEgw/n/TP9c9K8riQgHYx2XzjEhPfyptjQ==
sha() { openssl dgst "-$1" -binary "$2" | base64 -w0; }
# get FILE MINUTES KIND SUM URL...: each address in turn, up to 3 rounds, never past MINUTES in all. curl does not retry a
# 403 by itself, and one refused download once cost a render machine. Only the file with the pinned sum counts,
# wherever it came from. An address slower than 500 kB/s for 30 s is left.
get() {
  local f=$1 end=$((SECONDS + $2 * 60)) kind=$3 sum=$4 round url left; shift 4
  for round in 1 2 3; do
    for url in "$@"; do
      left=$((end - SECONDS)); [ "$left" -gt 0 ] || break 2
      if curl -sSfL --proto '=https' --proto-redir '=https' --connect-timeout 20 --max-time "$left" --speed-limit 500000 --speed-time 30 -o "$f" "$url" \
         && [ "$(sha "$kind" "$f")" = "$sum" ]; then return 0; fi
      echo "no good file from ${url%%/release/*}"
    done
    left=$((round * ${GET_WAIT:-20}))
    [ "$round" = 3 ] || [ $((SECONDS + left)) -ge "$end" ] || sleep "$left"
  done
  echo "download failed"; return 1
}
echo 'Acquire::Retries "4";' | sudo tee /etc/apt/apt.conf.d/80-retries > /dev/null
sudo apt-get update -qq
for part in "$@"; do case "$part" in
  base)       # the system's own Python seals and opens bundles
    sudo apt-get install -y -qq python3-cryptography util-linux iproute2 procps > /dev/null
    sudo install -d -o "$USER" -m 0711 /box /box/proxy
    ;;
  blender)
    sudo apt-get install -y -qq xvfb xauth libegl1 libgl1-mesa-dri libgl1 libxi6 libxxf86vm1 libxfixes3 libxrender1 \
      libxkbcommon0 libsm6 fonts-lato > /dev/null
    f=$(mktemp)
    get "$f" 25 sha256 "$BLENDER_SHA" "https://download.blender.org/release/$BLENDER" "https://mirrors.ocf.berkeley.edu/blender/release/$BLENDER" \
      "https://mirror.clarkson.edu/blender/release/$BLENDER" "https://mirrors.dotsrc.org/blender/release/$BLENDER"
    sudo mkdir -p /opt/blender
    sudo tar -xJf "$f" -C /opt/blender --strip-components=1 --no-same-owner
    rm -f "$f"
    ;;
  media)
    sudo apt-get install -y -qq ffmpeg fonts-lato > /dev/null
    ;;
  science)    # for sound.py and contact sheets, with the system's own Python
    sudo apt-get install -y -qq ffmpeg python3-numpy python3-scipy python3-pil python3-soundfile > /dev/null
    ;;
  claude)     # the program itself, checked, without npm's install scripts
    f=$(mktemp)
    get "$f" 8 sha512 "$CLAUDE_SHA512" "https://registry.npmjs.org/@anthropic-ai/claude-code-linux-x64/-/claude-code-linux-x64-${CLAUDE_CODE_VERSION}.tgz"
    sudo mkdir -p /opt/claude/bin
    sudo tar -xzf "$f" -C /opt/claude/bin --strip-components=1 --no-same-owner package/claude
    sudo chmod 0755 /opt/claude/bin/claude
    rm -f "$f"
    got=$(env -i HOME="$(mktemp -d)" PATH=/usr/bin:/bin /opt/claude/bin/claude --version)
    case "$got" in "${CLAUDE_CODE_VERSION}"*) ;; *) echo "wrong Claude Code version"; exit 1 ;; esac
    ;;
  *) echo "unknown part"; exit 2 ;;
esac; done
