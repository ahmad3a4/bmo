#!/usr/bin/env bash
# Step 3: train BMO's Arabic Piper voice on your PC's NVIDIA card.
#
# Runs in WSL2 Ubuntu on Windows (the Windows NVIDIA driver gives WSL the GPU;
# don't install a driver inside Ubuntu). One-time WSL setup, in an admin
# PowerShell:   wsl --install -d Ubuntu   then reboot and open "Ubuntu".
#
# On the Pi, start the transfer server first (it prints the token):
#   myenv/bin/python voice_training/arabic/transfer_server.py
# Then in Ubuntu on the PC:
#   bash train_wsl.sh <pi-address> <token> [epochs]
#
# It fine-tunes Piper's Arabic voice "kareem" (medium) on the dataset, then
# exports ar_SA-bmo-medium.onnx and sends it to the Pi. Training takes many
# hours; stop it any time with Ctrl+C and run the same command again to carry
# on. To only install the tools and the base voice (before the dataset is ready):
#   SETUP_ONLY=1 bash train_wsl.sh <pi-address> <token>
# To send the voice as it is right now without more training:
#   EXPORT_ONLY=1 bash train_wsl.sh <pi-address> <token>
set -euo pipefail

PI="${1:?usage: bash train_wsl.sh <pi-address> <token> [epochs]}"
TOKEN="${2:?the token printed by transfer_server.py on the Pi}"
# 1,400 epochs x 8,192-sample windows / ~74,000-sample clips = ~154 vocoder
# passes; Piper warns below ~150 the voice comes out underfit.
EPOCHS="${3:-1400}"
WORKERS="${WORKERS:-1}"       # data-loading processes; 4 ran Ubuntu out of memory on a 16 GB PC (10x slower)
BATCH="${BATCH:-16}"          # 8 GB card; lower to 12 or 8 if it runs out of memory
W="$HOME/bmo_ar_voice"
NAME="ar_SA-bmo-medium"
CKPT_URL="https://huggingface.co/datasets/rhasspy/piper-checkpoints/resolve/main/ar/ar_JO/kareem/medium/epoch%3D5079-step%3D1682020.ckpt"
CKPT_SHA="0c35979d7c8000f5dbd87a7975e593bb45b2c7e36512324a2641b8bda1410171"

say() { echo -e "\n\033[1;32m== $*\033[0m"; }
mkdir -p "$W" && cd "$W"

say "GPU"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || {
  echo "No GPU in WSL. Update the NVIDIA driver on Windows, then run: wsl --update"; exit 1; }

if [ ! -f piper1-gpl/.venv/.ready ]; then
  say "Installing Piper's training tools (first run only)"
  sudo apt-get update
  sudo apt-get install -y build-essential cmake ninja-build git curl python3-venv python3-dev
  [ -d piper1-gpl ] || git clone https://github.com/OHF-voice/piper1-gpl.git
  cd piper1-gpl
  python3 -m venv .venv
  . .venv/bin/activate
  pip install -U pip wheel
  pip install -e '.[train]'
  # Piper allows any torch below 3, but torch 2.16 dropped torch.jit.script,
  # which Piper's training code uses. 2.9.1 has it and runs on RTX 20/30/40.
  pip install "torch==2.9.1"
  [ -x ./build_monotonic_align.sh ] && ./build_monotonic_align.sh
  python3 setup.py build_ext --inplace
  touch .venv/.ready
  cd "$W"
fi
. piper1-gpl/.venv/bin/activate
# The package was renamed from piper to piper_tts in newer versions.
MOD=piper_tts; python3 -c "import piper_tts.train" 2>/dev/null || MOD=piper

if [ ! -f base.ckpt ]; then
  say "Downloading the Arabic base voice (kareem medium, 850 MB)"
  curl -fL -o base.ckpt.part "$CKPT_URL"
  echo "$CKPT_SHA  base.ckpt.part" | sha256sum -c -
  mv base.ckpt.part base.ckpt
fi

if [ -n "${SETUP_ONLY:-}" ]; then
  say "Setup done. Run the same command without SETUP_ONLY once BMO's recordings are ready."
  exit 0
fi

if [ ! -f dataset/metadata.csv ]; then
  say "Downloading the dataset from BMO"
  code=$(curl -s -w '%{http_code}' -H "X-Token: $TOKEN" -o dataset.tar.gz "http://$PI:8765/dataset.tar.gz")
  if [ "$code" = 409 ]; then rm -f dataset.tar.gz; echo "BMO is still recording the dataset. Try again later."; exit 1; fi
  [ "$code" = 200 ] || { echo "Couldn't get the dataset (HTTP $code). Is transfer_server.py running on the Pi?"; exit 1; }
  tar xzf dataset.tar.gz && rm dataset.tar.gz
fi
echo "$(wc -l < dataset/metadata.csv) clips"

LAST="$(ls -t train/lightning_logs/version_*/checkpoints/*.ckpt 2>/dev/null | head -1 || true)"
if [ -z "${EXPORT_ONLY:-}" ]; then
  if [ -n "$LAST" ]; then
    say "Carrying on from $LAST"
    START=(--ckpt_path "$LAST")
  else
    say "Training from kareem ($EPOCHS epochs; this takes many hours)"
    START=(--model.warmstart_ckpt "$W/base.ckpt")
  fi
  python3 -m "$MOD.train" fit \
    --data.voice_name "$NAME" \
    --data.csv_path "$W/dataset/metadata.csv" \
    --data.audio_dir "$W/dataset/wavs" \
    --model.sample_rate 22050 \
    --data.espeak_voice ar \
    --data.cache_dir "$W/cache" \
    --data.config_path "$W/$NAME.onnx.json" \
    --data.batch_size "$BATCH" \
    --data.num_workers "$WORKERS" \
    --model.mos_metric none \
    --trainer.max_epochs "$EPOCHS" \
    --trainer.default_root_dir "$W/train" \
    "${START[@]}" \
  || { echo; echo "Training stopped. Paste the error above to Claude."; exit 1; }
  LAST="$(ls -t train/lightning_logs/version_*/checkpoints/*.ckpt | head -1)"
fi

[ -n "$LAST" ] || { echo "No checkpoint to export yet."; exit 1; }
say "Exporting $LAST"
python3 -m "$MOD.train.export_onnx" --checkpoint "$LAST" --output-file "$W/$NAME.onnx"

say "Sending the voice to BMO"
for f in "$NAME.onnx" "$NAME.onnx.json"; do
  curl -f -X POST -H "X-Token: $TOKEN" --data-binary "@$W/$f" "http://$PI:8765/upload?name=$f"
done
say "Done. Tell Claude the voice is on the Pi."
