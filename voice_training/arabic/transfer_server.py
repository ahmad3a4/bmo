#!/usr/bin/env python3
"""
Step 3 helper: move files between BMO's Pi and the training PC.

Run it on the Pi while you train:
    myenv/bin/python voice_training/arabic/transfer_server.py

It prints a token. With that token, the PC can:
  GET  /train_wsl.sh                the training script (PC, WSL)
  GET  /train_colab.ipynb           the training notebook (Google Colab)
  GET  /dataset.tar.gz              the recorded dataset (wavs + metadata.csv),
                                    once make_dataset.py has finished (READY file)
  POST /upload?name=<file>          send back the trained voice; only
                                    ar_SA-bmo-medium.onnx and its .onnx.json
                                    are accepted, and they go into voices/
Stop it with Ctrl+C when you're done.
"""
import http.server
import io
import os
import re
import secrets
import socket
import sys
import tarfile
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(ROOT, "data", "arabic_voice_dataset")
VOICES = os.path.join(ROOT, "voices")
# BMO_TRANSFER_TOKEN keeps the same token across restarts.
TOKEN = os.environ.get("BMO_TRANSFER_TOKEN") or secrets.token_hex(8)
ALLOWED = re.compile(r"^ar_SA-bmo-medium\.onnx(\.json)?$")
PORT = 8765


def dataset_tar():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(os.path.join(DATA, "metadata.csv"), arcname="dataset/metadata.csv")
        tar.add(os.path.join(DATA, "wavs"), arcname="dataset/wavs")
    return buf.getvalue()


class Handler(http.server.BaseHTTPRequestHandler):
    def _ok(self):
        if self.headers.get("X-Token") != TOKEN:
            self.send_error(403, "wrong token")
            return False
        return True

    def do_GET(self):
        if not self._ok():
            return
        here = os.path.dirname(os.path.abspath(__file__))
        if self.path in ("/train_wsl.sh", "/train_colab.ipynb"):
            with open(os.path.join(here, self.path[1:]), "rb") as f:
                body, kind = f.read(), "application/octet-stream"
        elif self.path == "/dataset.tar.gz":
            if not os.path.exists(os.path.join(DATA, "READY")):
                self.send_error(409, "dataset still recording; try again later")
                return
            body, kind = dataset_tar(), "application/gzip"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self._ok():
            return
        url = urllib.parse.urlparse(self.path)
        name = urllib.parse.parse_qs(url.query).get("name", [""])[0]
        if url.path != "/upload" or not ALLOWED.match(name):
            self.send_error(400, "only ar_SA-bmo-medium.onnx and .onnx.json")
            return
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size < 300_000_000:
            self.send_error(400, "bad size")
            return
        tmp = os.path.join(VOICES, name + ".part")
        with open(tmp, "wb") as f:
            left = size
            while left:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            os.remove(tmp)
            self.send_error(400, "upload cut short")
            return
        os.replace(tmp, os.path.join(VOICES, name))
        print(f"Received {name} ({size / 1e6:.1f} MB) into voices/", flush=True)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"saved\n")


def main():
    if not os.path.exists(os.path.join(DATA, "metadata.csv")):
        sys.exit("No dataset yet: run make_dataset.py first.")
    ip = socket.gethostbyname(socket.gethostname())
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except OSError:
        pass
    print(f"Transfer server on http://{ip}:{PORT}", flush=True)
    print(f"Token: {TOKEN}", flush=True)
    print(f"On the PC (in WSL):\n  curl -fH 'X-Token: {TOKEN}' -o train_wsl.sh http://{ip}:{PORT}/train_wsl.sh"
          f" && bash train_wsl.sh {ip} {TOKEN}", flush=True)
    http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
