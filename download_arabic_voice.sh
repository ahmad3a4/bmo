#!/usr/bin/env bash
# Downloads the offline Arabic voice (about 60 MB) into voices/.  Run: bash download_arabic_voice.sh
set -uo pipefail
VOICES="$(cd "$(dirname "$0")" && pwd)/voices"
NAME="ar_JO-kareem-low"
URL="https://huggingface.co/rhasspy/piper-voices/resolve/main/ar/ar_JO/kareem/low"
mkdir -p "$VOICES"

for file in "$NAME.onnx" "$NAME.onnx.json"; do
    out="$VOICES/$file"
    # Compare with the server's size: a download cut off at 8 MB once passed as complete.
    size="$(curl -sIL "$URL/$file" | grep -i '^content-length' | tail -1 | tr -dc '0-9')"
    if [ -s "$out" ] && { [ -z "$size" ] || [ "$(stat -c%s "$out")" = "$size" ]; }; then
        echo "  $file is already here."
    elif curl -fL --retry 3 --progress-bar -o "$out.part" "$URL/$file" && mv "$out.part" "$out"; then
        echo "  $file downloaded."
    else
        rm -f "$out.part"
        echo "  $file didn't download. Check the internet and run this again." >&2
        exit 1
    fi
done
