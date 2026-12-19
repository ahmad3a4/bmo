"""
Train BMO's Arabic Piper voice on Google Colab, with nothing passing through
your PC. Runs from the bootstrap cell that unpacks it (see colab_bundle.sh):

    %run /content/work/train_colab.py           # install, train, export, send
    %run /content/work/train_colab.py export    # just export + send what's there now

Steps (each skipped when already done):
  1. Google Drive at MyDrive/bmo_ar_voice keeps the base voice and progress.
  2. Installs Piper's training tools (torch 2.9.1: newer ones dropped torch.jit.script).
  3. Trains from kareem (medium), 1,400 epochs, copying last.ckpt to Drive every
     15 minutes; after a disconnect, run the bootstrap cell again to carry on.
  4. Exports ar_SA-bmo-medium.onnx (+ .json), encrypts it with the bundle's
     password and uploads it to temp.sh for 3 days. Paste the printed link to Claude.
"""
import glob
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

WORK = "/content/work"
DRIVE = "/content/drive/MyDrive/bmo_ar_voice"
NAME = "ar_SA-bmo-medium"
# ~154 vocoder passes at 1,400; Piper wants at least ~150. Set BMO_EPOCHS in the
# bootstrap cell to fit your Colab units (the learning-rate schedule follows it).
EPOCHS = int(os.environ.get("BMO_EPOCHS", "1400"))
PIPER = "/content/piper1-gpl"
BASE_URL = ("https://huggingface.co/datasets/rhasspy/piper-checkpoints/resolve/main/"
            "ar/ar_JO/kareem/medium/epoch%3D5079-step%3D1682020.ckpt")
BASE_SHA = "0c35979d7c8000f5dbd87a7975e593bb45b2c7e36512324a2641b8bda1410171"
SAVED = os.path.join(DRIVE, "last.ckpt")
TRAIN = f"{WORK}/train"
UPLOAD = "https://temp.sh/upload"  # keeps files 3 days


def sh(cmd, **kw):
    print("$", cmd, flush=True)
    subprocess.run(cmd, shell=True, check=True, **kw)


def mount_drive():
    if not os.path.isdir("/content/drive/MyDrive"):
        from google.colab import drive
        drive.mount("/content/drive")
    os.makedirs(DRIVE, exist_ok=True)


def gpu_settings():
    out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout.strip()
    if not out:
        sys.exit("No GPU. Runtime > Change runtime type > A100 GPU, then run the cell again.")
    name, mem = [x.strip() for x in out.split(",")[:2]]
    ram_gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    batch = int(os.environ.get("BMO_BATCH", 32 if int(mem) >= 20000 else 16))
    workers = 4 if ram_gb >= 40 else 1  # each worker loads its own torch
    print(f"GPU {name} ({int(mem) // 1024} GB), {ram_gb:.0f} GB RAM -> batch {batch}, workers {workers}")
    if "A100" not in name and "H100" not in name:
        print("Note: not an A100. An L4 is about as fast as an RTX 3060 Ti; a T4 is slower.")
    return batch, workers


def install():
    marker = os.path.join(PIPER, ".ready")
    if not os.path.exists(marker):
        if not os.path.isdir(PIPER):
            sh(f"git clone -q https://github.com/OHF-voice/piper1-gpl.git {PIPER}")
        sh("pip install -q -e '.[train]' 'torch==2.9.1'", cwd=PIPER)
        # Colab's torchvision/torchaudio are built for its newer torch and break
        # importing lightning once torch is 2.9.1; Piper's training uses neither.
        sh(f"{sys.executable} -m pip uninstall -y -q torchvision torchaudio || true")
        if os.path.exists(f"{PIPER}/build_monotonic_align.sh"):
            sh("bash ./build_monotonic_align.sh > /dev/null", cwd=PIPER)
        sh("python setup.py build_ext --inplace > /dev/null", cwd=PIPER)
        open(marker, "w").close()
    # pip sometimes reports torchvision "not installed" while a copy still sits
    # in dist-packages; if lightning won't import because of it, move it aside.
    ok = subprocess.run([sys.executable, "-c", "import lightning"], capture_output=True, text=True)
    if ok.returncode != 0 and "torchvision" in ok.stderr:
        for pkg in ("torchvision", "torchaudio"):
            spec = importlib.util.find_spec(pkg)
            if spec and spec.submodule_search_locations:
                d = list(spec.submodule_search_locations)[0]
                os.rename(d, d + ".disabled")
                print("Moved aside", d)
    sys.path.insert(0, f"{PIPER}/src")
    os.environ["PYTHONPATH"] = f"{PIPER}/src"
    return "piper_tts" if importlib.util.find_spec("piper_tts") else "piper"


def base_checkpoint():
    path = os.path.join(DRIVE, "kareem_medium.ckpt")
    if not os.path.exists(path):
        print("Downloading kareem (850 MB)...", flush=True)
        urllib.request.urlretrieve(BASE_URL, path + ".part")
        h = hashlib.sha256()
        with open(path + ".part", "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        if h.hexdigest() != BASE_SHA:
            os.remove(path + ".part")
            sys.exit("kareem checksum mismatch; run again")
        os.replace(path + ".part", path)
    return path


def prepare_audio():
    """The bundle carries FLAC (lossless, 60% of the size) for a slow home
    upload; Piper's list names .wav files, so turn them back into WAV."""
    wavs = f"{WORK}/dataset/wavs"
    if glob.glob(f"{wavs}/*.flac"):
        print("Unpacking FLAC to WAV...", flush=True)
        sh(f"cd {wavs} && ls *.flac | xargs -P 8 -I{{}} sh -c "
           "'ffmpeg -loglevel error -y -i \"$1\" \"${1%.flac}.wav\" && rm \"$1\"' _ {}")
    print(len(glob.glob(f"{wavs}/*.wav")), "clips ready", flush=True)


def newest_ckpt():
    c = glob.glob(f"{TRAIN}/lightning_logs/version_*/checkpoints/last.ckpt")
    return max(c, key=os.path.getmtime) if c else None


def save_to_drive():
    c = newest_ckpt()
    if c and (not os.path.exists(SAVED) or os.path.getmtime(c) > os.path.getmtime(SAVED)):
        shutil.copy(c, SAVED + ".part")
        os.replace(SAVED + ".part", SAVED)
        print(f"\n[progress saved to Drive {time.strftime('%H:%M')}]", flush=True)


def train(mod, base, batch, workers):
    stop = threading.Event()

    def keep_saving():
        while not stop.wait(15 * 60):
            try:
                save_to_drive()
            except Exception as e:
                print("Drive copy failed:", e)

    threading.Thread(target=keep_saving, daemon=True).start()
    resume = os.path.exists(SAVED)
    print("Carrying on from the copy in Drive" if resume else "Starting from kareem", flush=True)
    args = [sys.executable, "-m", f"{mod}.train", "fit",
            "--data.voice_name", NAME,
            "--data.csv_path", f"{WORK}/dataset/metadata.csv",
            "--data.audio_dir", f"{WORK}/dataset/wavs",
            "--model.sample_rate", "22050",
            "--data.espeak_voice", "ar",
            "--data.cache_dir", f"{WORK}/cache",
            "--data.config_path", os.path.join(DRIVE, f"{NAME}.onnx.json"),
            "--data.batch_size", str(batch),
            "--data.num_workers", str(workers),
            "--model.mos_metric", "none",
            "--trainer.max_epochs", str(EPOCHS),
            "--trainer.default_root_dir", TRAIN]
    args += ["--ckpt_path", SAVED] if resume else ["--model.warmstart_ckpt", base]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    try:
        for line in p.stdout:
            print(line, end="", flush=True)
        p.wait()
    except KeyboardInterrupt:
        p.terminate()
        p.wait()
        print("\nStopped.")
    finally:
        stop.set()
        save_to_drive()
    return p.returncode == 0


def export_and_send(mod):
    ck = newest_ckpt() or (SAVED if os.path.exists(SAVED) else None)
    if not ck:
        sys.exit("Nothing to export yet.")
    out = os.path.join(DRIVE, f"{NAME}.onnx")
    print("Exporting", ck, flush=True)
    sh(f'{sys.executable} -m {mod}.train.export_onnx --checkpoint "{ck}" --output-file "{out}"')
    pw = open(f"{WORK}/password").read().strip()
    pack = f"{WORK}/voice.tar.gz"
    sh(f'tar czf {pack} -C "{DRIVE}" {NAME}.onnx {NAME}.onnx.json')
    sh(f"openssl enc -aes-256-cbc -pbkdf2 -salt -pass file:{WORK}/password -in {pack} -out {pack}.enc")
    r = subprocess.run(["curl", "-s", "-F", f"file=@{pack}.enc", UPLOAD], capture_output=True, text=True)
    link = r.stdout.strip()
    print("\n" + "=" * 60)
    if link.startswith("https://"):
        print("Voice ready. Paste this link to Claude:\n\n   ", link)
    else:
        print("Upload failed:", r.stdout[:200], r.stderr[:200])
        print("The voice is in Google Drive: bmo_ar_voice/" + NAME + ".onnx")
    print("=" * 60)


def main():
    mount_drive()
    batch, workers = gpu_settings()
    mod = install()
    if "export" in sys.argv[1:]:
        export_and_send(mod)
        return
    base = base_checkpoint()
    prepare_audio()
    if train(mod, base, batch, workers):
        export_and_send(mod)
    else:
        print("Training stopped before the end. Run the cell again to carry on, "
              "or `%run /content/work/train_colab.py export` to send the voice as it is.")


main()
