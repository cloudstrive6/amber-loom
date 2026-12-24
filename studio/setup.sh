#!/usr/bin/env bash
# Tools for the jobs, pinned. Usage: setup.sh base | blender | media | science | claude
set -euo pipefail
BLENDER_SHA=1188b95cc12321c770b631939f7c25a096910b6f884a990bf9c0f62d52b38aec
CLAUDE_SHA512=y3pQEBNAePKR6PDXqF7qRw1nP7CokRVdrDu4yfCncD3nI8wNwOSMBEgw/n/TP9c9K8riQgHYx2XzjEhPfyptjQ==
get() { curl -sSfL --proto '=https' --retry 4 -o "$1" "$2"; }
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
    get "$f" https://download.blender.org/release/Blender4.5/blender-4.5.0-linux-x64.tar.xz
    echo "$BLENDER_SHA  $f" | sha256sum -c --quiet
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
    get "$f" "https://registry.npmjs.org/@anthropic-ai/claude-code-linux-x64/-/claude-code-linux-x64-${CLAUDE_CODE_VERSION}.tgz"
    [ "$(openssl dgst -sha512 -binary "$f" | base64 -w0)" = "$CLAUDE_SHA512" ] || { echo "Claude Code is not the pinned file"; exit 1; }
    sudo mkdir -p /opt/claude/bin
    sudo tar -xzf "$f" -C /opt/claude/bin --strip-components=1 --no-same-owner package/claude
    sudo chmod 0755 /opt/claude/bin/claude
    rm -f "$f"
    got=$(env -i HOME="$(mktemp -d)" PATH=/usr/bin:/bin /opt/claude/bin/claude --version)
    case "$got" in "${CLAUDE_CODE_VERSION}"*) ;; *) echo "wrong Claude Code version"; exit 1 ;; esac
    ;;
  *) echo "unknown part"; exit 2 ;;
esac; done
