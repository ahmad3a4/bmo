"""Fake Shelly / WLED / Tasmota devices on 127.0.0.1, for the offline tests."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs


def serve(kind):
    """Start a fake device; returns (host:port, state dict, server)."""
    state = {"on": False, "bri": 50, "rgb": None}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if kind == "shelly2":
                if u.path == "/rpc/Shelly.GetDeviceInfo":
                    return self._send({"id": "shellyplus1-abc", "gen": 2, "app": "Plus1", "model": "SNSW", "name": None})
                if u.path == "/rpc/Shelly.GetStatus":
                    return self._send({"switch:0": {"output": state["on"]}, "sys": {}})
                if u.path == "/rpc/Switch.GetConfig":
                    return self._send({"name": "Kettle"})
                if u.path == "/rpc/Switch.Set":
                    state["on"] = q.get("on") == "true"
                    return self._send({"was_on": not state["on"]})
                if u.path == "/rpc/Switch.GetStatus":
                    return self._send({"output": state["on"]})
            if kind == "wled":
                if u.path == "/json/info":
                    return self._send({"brand": "WLED", "name": "Desk Strip", "mac": "aabbcc", "leds": {}})
                if u.path == "/json/state":
                    return self._send({"on": state["on"], "bri": round(state["bri"] * 2.55)})
            if kind == "tasmota" and u.path == "/cm":
                c = q.get("cmnd", "")
                if c == "Status 0":
                    return self._send({"Status": {"DeviceName": "Tasmota", "FriendlyName": ["Fan"]},
                                       "StatusNET": {"Mac": "11:22"}, "StatusSTS": {"POWER": "OFF"}})
                if c.startswith("Power"):
                    if " " in c:
                        state["on"] = c.split()[1] == "on"
                    return self._send({"POWER": "ON" if state["on"] else "OFF"})
            self._send({"error": "not found"}, 404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if "on" in body:
                state["on"] = body["on"] is True
            if "bri" in body:
                state["bri"] = round(body["bri"] / 2.55)
            if "seg" in body:
                state["rgb"] = body["seg"][0]["col"][0]
            self._send({"success": True})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"127.0.0.1:{srv.server_address[1]}", state, srv
