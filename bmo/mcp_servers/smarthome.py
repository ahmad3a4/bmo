"""
BMO's smart-home MCP server: finds devices on the home Wi-Fi by itself and
controls them locally, with no accounts and no setup.

Found automatically, controlled with no account:
    Shelly (all generations), WLED, Tasmota, Yeelight (with "LAN control" on in
    its app), TP-Link Kasa, Chromecast / Google Nest speakers
Found automatically, one button press:
    Philips Hue (press the bridge's button, then "scan for devices")
Found, but they need an account to control:
    Tuya / Smart Life

How it finds them: it listens for mDNS announcements all the time (a device
plugged in shows up within seconds), and every 10 minutes it pings the whole
network, asks each device with a web page what it is, and sends the Yeelight
and Kasa discovery broadcasts. What it found, and the names the owner gave
devices ("سمي هاد ضو الصالون"), are kept in data/smarthome.json.

BMO starts it from "mcp_servers" in config.json:
    "smarthome": {"command": "<python>", "args": ["bmo/mcp_servers/smarthome.py"]}
"""
import asyncio
import colorsys
import concurrent.futures as cf
import difflib
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import uuid as uuidlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import requests                                                  # noqa: E402
from bmo.log import get_log, once                                # noqa: E402
from bmo.paths import CONFIG_PATH, DATA_DIR                      # noqa: E402

log = get_log("SMARTHOME")                  # warnings go to data/mcp_smarthome.log

STATE_FILE = os.path.join(DATA_DIR, "smarthome.json")
SCAN_EVERY = 600          # seconds between full network scans
HTTP_TIMEOUT = 2.5

LIGHT, PLUG, SPEAKER, OTHER = "light", "plug", "speaker", "other"
# Words people use for each kind, to find "the light" when there is only one.
KIND_WORDS = {
    LIGHT: {"light", "lights", "lamp", "bulb", "led", "strip", "ضو", "ضوء", "ضواو", "اضواء", "اضاءه",
            "لمبه", "لمبات", "نور", "انوار", "ليت", "ليتات", "شريط"},
    PLUG: {"plug", "socket", "switch", "relay", "outlet", "fan", "heater", "kettle", "ac", "فيش", "فيشه",
           "بلك", "قابس", "مفتاح", "مروحه", "سخان", "غلايه", "ابريق", "مكيف", "كهربا"},
    SPEAKER: {"speaker", "nest", "chromecast", "cast", "سماعه", "سبيكر", "كروم"},
}
# Arabic words → the English a device's own name probably uses ("الغلاية" finds "Kettle").
SYNONYMS = {
    "غلايه": "kettle", "ابريق": "kettle", "مروحه": "fan", "مكيف": "ac", "سخان": "heater",
    "ضو": "light", "ضوء": "light", "لمبه": "lamp", "نور": "light", "شريط": "strip", "فيش": "plug",
    "فيشه": "plug", "بلك": "plug", "سماعه": "speaker", "صالون": "living", "صاله": "living",
    "مطبخ": "kitchen", "نوم": "bedroom", "غرفه": "room", "حمام": "bathroom", "مكتب": "office",
    "مدخل": "entrance", "برا": "outdoor", "حديقه": "garden", "تلفزيون": "tv", "مكتبي": "desk",
    "طاوله": "desk", "اولاد": "kids", "ضيوف": "guest",
}
ALL_WORDS = {"all", "every", "كل", "كلهم", "الكل", "جميع"}

COLORS = {
    "red": (255, 0, 0), "احمر": (255, 0, 0), "green": (0, 255, 0), "اخضر": (0, 255, 0),
    "blue": (0, 0, 255), "ازرق": (0, 0, 255), "white": (255, 255, 255), "ابيض": (255, 255, 255),
    "warm": (255, 170, 80), "warm white": (255, 170, 80), "دافي": (255, 170, 80), "اصفر": (255, 200, 0),
    "yellow": (255, 200, 0), "orange": (255, 110, 0), "برتقالي": (255, 110, 0), "purple": (140, 0, 255),
    "بنفسجي": (140, 0, 255), "موف": (140, 0, 255), "pink": (255, 60, 160), "زهري": (255, 60, 160),
    "وردي": (255, 60, 160), "cyan": (0, 255, 255), "سماوي": (0, 255, 255), "تركوازي": (0, 220, 200),
}


# ── Names ─────────────────────────────────────────────────────────────────────
def norm(text):
    """Lower case; Arabic letters folded (أ→ا, ة→ه, ى→ي), harakat and "ال" dropped."""
    t = (text or "").lower()
    t = re.sub(r"[\u064B-\u0652\u0640]", "", t)
    t = t.translate(str.maketrans("أإآىة", "ااايه"))
    t = re.sub(r"[^\w\s]", " ", t)
    words = [w[2:] if w.startswith("ال") and len(w) > 3 else w for w in t.split()]
    return " ".join(w for w in words if w not in ("the", "my"))


def parse_color(value):
    v = norm(value)
    if v in COLORS:
        return COLORS[v]
    for name, rgb in COLORS.items():
        if name in v.split():
            return rgb
    m = re.fullmatch(r"#?([0-9a-f]{6})", (value or "").strip().lower())
    if m:
        h = m.group(1)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    return None


def pct(value, default=None):
    m = re.search(r"\d{1,3}", str(value or ""))
    return max(0, min(100, int(m.group()))) if m else default


# ── HTTP-based devices: Shelly, WLED, Tasmota ─────────────────────────────────
def _get(url, **kw):
    r = requests.get(url, timeout=HTTP_TIMEOUT, **kw)
    r.raise_for_status()
    return r.json()


def probe_http(host):
    """Device records for whatever answers at http://host, or []."""
    base = f"http://{host}"
    found = []
    # Shelly Gen2+ (Plus, Pro, Gen3, Gen4)
    try:
        info = _get(f"{base}/rpc/Shelly.GetDeviceInfo")
        if info.get("id") and (info.get("gen") or 0) >= 2:
            status = _get(f"{base}/rpc/Shelly.GetStatus")
            for key in status:
                comp, _, ch = key.partition(":")
                if comp not in ("switch", "light") or not ch.isdigit():
                    continue
                name = ""
                try:
                    name = _get(f"{base}/rpc/{comp.capitalize()}.GetConfig", params={"id": ch}).get("name") or ""
                except Exception as e:
                    log.debug(f"{host} doesn't say what {key} is called: {e}")
                found.append({"id": f"shelly:{info['id']}:{key}", "kind": "shelly2", "host": host,
                              "type": LIGHT if comp == "light" else PLUG, "channel": int(ch), "comp": comp,
                              "name": name or info.get("name") or f"Shelly {info.get('app', '')} {ch}".strip(),
                              "model": info.get("model", "")})
            return found
    except Exception as e:
        log.debug(f"{host} isn't a new Shelly: {e}")
    # Shelly Gen1
    try:
        info = _get(f"{base}/shelly")
        if "type" in info and "mac" in info and "gen" not in info:
            settings = _get(f"{base}/settings")
            for comp, items in (("relay", settings.get("relays") or []), ("light", settings.get("lights") or [])):
                for i, item in enumerate(items):
                    found.append({"id": f"shelly:{info['mac']}:{comp}:{i}", "kind": "shelly1", "host": host,
                                  "type": LIGHT if comp == "light" else PLUG, "channel": i, "comp": comp,
                                  "name": (item or {}).get("name") or settings.get("name") or f"Shelly {info['type']} {i}",
                                  "model": info["type"]})
            return found
    except Exception as e:
        log.debug(f"{host} isn't an old Shelly: {e}")
    # WLED
    try:
        info = _get(f"{base}/json/info")
        if info.get("brand") == "WLED" or "leds" in info:
            return [{"id": f"wled:{info.get('mac', host)}", "kind": "wled", "host": host, "type": LIGHT,
                     "name": info.get("name") or "WLED", "model": "WLED"}]
    except Exception as e:
        log.debug(f"{host} isn't a WLED light: {e}")
    # Tasmota
    try:
        st = _get(f"{base}/cm", params={"cmnd": "Status 0"})
        if "Status" in st:
            s = st["Status"]
            names = s.get("FriendlyName") or [s.get("DeviceName") or "Tasmota"]
            is_light = "Dimmer" in (st.get("StatusSTS") or {})
            mac = (st.get("StatusNET") or {}).get("Mac", host)
            for i, n in enumerate(names, 1):
                found.append({"id": f"tasmota:{mac}:{i}", "kind": "tasmota", "host": host, "channel": i,
                              "relays": len(names), "type": LIGHT if is_light else PLUG,
                              "name": n or f"Tasmota {i}", "model": s.get("DeviceName", "Tasmota")})
            return found
    except Exception as e:
        log.debug(f"{host} isn't a Tasmota device: {e}")
    return found


def _shelly_act(dev, action, value):
    base, ch = f"http://{dev['host']}", dev["channel"]
    if dev["kind"] == "shelly2":
        comp = dev["comp"].capitalize()
        if action == "status":
            st = _get(f"{base}/rpc/{comp}.GetStatus", params={"id": ch})
            b = f", brightness {st['brightness']}%" if "brightness" in st else ""
            return f"{'on' if st.get('output') else 'off'}{b}"
        if action == "toggle":
            _get(f"{base}/rpc/{comp}.Toggle", params={"id": ch})
        elif action == "brightness" and dev["comp"] == "light":
            _get(f"{base}/rpc/Light.Set", params={"id": ch, "on": "true", "brightness": pct(value, 100)})
        elif action in ("on", "off"):
            _get(f"{base}/rpc/{comp}.Set", params={"id": ch, "on": "true" if action == "on" else "false"})
        else:
            return None
        return "done"
    path = f"{base}/{dev['comp']}/{ch}"
    if action == "status":
        st = _get(f"{base}/status")
        item = (st.get("relays") if dev["comp"] == "relay" else st.get("lights") or [{}])[ch]
        b = f", brightness {item['brightness']}%" if "brightness" in item else ""
        return f"{'on' if item.get('ison') else 'off'}{b}"
    if action in ("on", "off", "toggle"):
        _get(path, params={"turn": action})
    elif action == "brightness" and dev["comp"] == "light":
        _get(path, params={"turn": "on", "brightness": pct(value, 100)})
    else:
        return None
    return "done"


def _wled_act(dev, action, value):
    url = f"http://{dev['host']}/json/state"
    if action == "status":
        st = _get(url)
        return f"{'on' if st.get('on') else 'off'}, brightness {round(st.get('bri', 0) / 2.55)}%"
    body = {"on": True} if action == "on" else {"on": False} if action == "off" else \
        {"on": "t"} if action == "toggle" else None
    if action == "brightness":
        body = {"on": True, "bri": max(1, round(pct(value, 100) * 2.55))}
    elif action == "color":
        rgb = parse_color(value)
        if not rgb:
            return f"I don't know the colour {value!r}."
        body = {"on": True, "seg": [{"col": [list(rgb)]}]}
    if body is None:
        return None
    requests.post(url, json=body, timeout=HTTP_TIMEOUT).raise_for_status()
    return "done"


def _tasmota_act(dev, action, value):
    def cmd(c):
        return _get(f"http://{dev['host']}/cm", params={"cmnd": c})
    power = "Power" + (str(dev["channel"]) if dev.get("relays", 1) > 1 else "")
    if action == "status":
        st = cmd(power)
        return str(next(iter(st.values()), "unknown")).lower()
    if action in ("on", "off", "toggle"):
        cmd(f"{power} {action}")
    elif action == "brightness":
        cmd(f"Dimmer {pct(value, 100)}")
    elif action == "color":
        rgb = parse_color(value)
        if not rgb:
            return f"I don't know the colour {value!r}."
        cmd("Color " + ",".join(map(str, rgb)))
    else:
        return None
    return "done"


# ── Yeelight ──────────────────────────────────────────────────────────────────
def discover_yeelight(timeout=2.5):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.5)
    s.sendto(b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1982\r\nMAN: "ssdp:discover"\r\nST: wifi_bulb\r\n',
             ("239.255.255.250", 1982))
    out, end = {}, time.time() + timeout
    while time.time() < end:
        try:
            data, addr = s.recvfrom(4096)
        except socket.timeout:
            continue                    # nobody answered in this half second
        h = {k.lower(): v.strip() for k, v in re.findall(r"(?m)^([\w\-]+):(.*?)\r?$", data.decode(errors="ignore"))}
        if h.get("id"):
            out[h["id"]] = {"id": f"yeelight:{h['id']}", "kind": "yeelight", "host": addr[0], "type": LIGHT,
                            "name": h.get("name") or f"Yeelight {h.get('model', '')}".strip(),
                            "model": h.get("model", "")}
    s.close()
    return list(out.values())


def _yeelight(dev, method, params):
    with socket.create_connection((dev["host"], 55443), timeout=HTTP_TIMEOUT) as c:
        c.sendall((json.dumps({"id": 1, "method": method, "params": params}) + "\r\n").encode())
        c.settimeout(HTTP_TIMEOUT)
        buf = b""
        while b"\r\n" not in buf:
            chunk = c.recv(1024)
            if not chunk:
                break
            buf += chunk
    for line in buf.decode(errors="ignore").splitlines():
        msg = json.loads(line)
        if msg.get("id") == 1:
            if "error" in msg:
                raise RuntimeError(msg["error"].get("message", "error"))
            return msg.get("result")
    return None


def _yeelight_act(dev, action, value):
    try:
        if action == "status":
            p, b = _yeelight(dev, "get_prop", ["power", "bright"])
            return f"{p}, brightness {b}%"
        if action in ("on", "off"):
            _yeelight(dev, "set_power", [action, "smooth", 300])
        elif action == "toggle":
            _yeelight(dev, "toggle", [])
        elif action == "brightness":
            _yeelight(dev, "set_power", ["on", "smooth", 300])
            _yeelight(dev, "set_bright", [max(1, pct(value, 100)), "smooth", 300])
        elif action == "color":
            rgb = parse_color(value)
            if not rgb:
                return f"I don't know the colour {value!r}."
            _yeelight(dev, "set_power", ["on", "smooth", 300])
            _yeelight(dev, "set_rgb", [rgb[0] * 65536 + rgb[1] * 256 + rgb[2], "smooth", 300])
        else:
            return None
    except ConnectionRefusedError:
        return "The Yeelight refused: turn on 'LAN control' for it in the Yeelight app."
    return "done"


# ── TP-Link Kasa ──────────────────────────────────────────────────────────────
def discover_kasa(timeout=3):
    try:
        from kasa import Discover
    except ImportError:
        return []

    async def run():
        found = await Discover.discover(discovery_timeout=timeout)
        out = []
        for host, d in found.items():
            try:
                await d.update()
                light = "Light" in getattr(d, "modules", {})
                out.append({"id": f"kasa:{d.mac}", "kind": "kasa", "host": host, "type": LIGHT if light else PLUG,
                            "name": d.alias or d.model, "model": d.model})
            except Exception as e:      # newer models need a TP-Link account login
                once(log, f"Found a TP-Link device at {host}, but couldn't use it: {e}")
            finally:
                try:
                    await d.disconnect()
                except Exception as e:
                    log.debug(f"Leaving {host}: {e}")
        return out
    try:
        return asyncio.run(run())
    except Exception:
        return []


def _kasa_act(dev, action, value):
    from kasa import Device

    async def run():
        d = await Device.connect(host=dev["host"])
        try:
            await d.update()
            light = d.modules.get("Light") if hasattr(d, "modules") else None
            if action == "status":
                b = f", brightness {light.brightness}%" if light is not None and hasattr(light, "brightness") else ""
                return f"{'on' if d.is_on else 'off'}{b}"
            if action == "on":
                await d.turn_on()
            elif action == "off":
                await d.turn_off()
            elif action == "toggle":
                await (d.turn_off() if d.is_on else d.turn_on())
            elif action == "brightness" and light is not None:
                await light.set_brightness(max(1, pct(value, 100)))
            elif action == "color" and light is not None:
                rgb = parse_color(value)
                if not rgb:
                    return f"I don't know the colour {value!r}."
                h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
                await light.set_hsv(round(h * 360), round(s * 100), max(1, round(v * 100)))
            else:
                return None
            return "done"
        finally:
            await d.disconnect()
    return asyncio.run(run())


# ── Philips Hue ───────────────────────────────────────────────────────────────
def hue_pair(host):
    """The bridge's API user name once its button was pressed, else None."""
    r = requests.post(f"http://{host}/api", json={"devicetype": "bmo#pi"}, timeout=HTTP_TIMEOUT).json()
    for item in r:
        if "success" in item:
            return item["success"]["username"]
    return None


def hue_devices(bridge_id, host, user):
    base = f"http://{host}/api/{user}"
    out = []
    for lid, l in (_get(f"{base}/lights") or {}).items():
        out.append({"id": f"hue:{bridge_id}:light:{lid}", "kind": "hue", "host": host, "type": LIGHT,
                    "path": f"lights/{lid}/state", "name": l.get("name", f"Hue {lid}"), "model": l.get("modelid", ""),
                    "bridge": bridge_id})
    for gid, g in (_get(f"{base}/groups") or {}).items():
        if g.get("type") in ("Room", "Zone"):
            out.append({"id": f"hue:{bridge_id}:group:{gid}", "kind": "hue", "host": host, "type": LIGHT,
                        "path": f"groups/{gid}/action", "name": g.get("name", f"Room {gid}"),
                        "model": g["type"].lower(), "bridge": bridge_id})
    return out


def _hue_act(dev, action, value, user):
    base = f"http://{dev['host']}/api/{user}"
    if action == "status":
        path = dev["path"].rsplit("/", 1)[0]
        st = _get(f"{base}/{path}")
        state = st.get("state") or st.get("action") or {}
        on = st.get("state", {}).get("any_on", state.get("on"))
        return f"{'on' if on else 'off'}, brightness {round(state.get('bri', 0) / 2.54)}%"
    if action in ("on", "off"):
        body = {"on": action == "on"}
    elif action == "toggle":
        cur = _hue_act(dev, "status", None, user)
        body = {"on": not cur.startswith("on")}
    elif action == "brightness":
        body = {"on": True, "bri": max(1, round(pct(value, 100) * 2.54))}
    elif action == "color":
        rgb = parse_color(value)
        if not rgb:
            return f"I don't know the colour {value!r}."
        h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
        body = {"on": True, "hue": round(h * 65535), "sat": round(s * 254), "bri": max(1, round(v * 254))}
    else:
        return None
    requests.put(f"{base}/{dev['path']}", json=body, timeout=HTTP_TIMEOUT).raise_for_status()
    return "done"


# ── Chromecast / Nest speakers ────────────────────────────────────────────────
_casts = {}


def _cast_act(dev, action, value):
    import pychromecast
    cast = _casts.get(dev["id"])
    if cast is None:
        cast = pychromecast.get_chromecast_from_host(
            (dev["host"], dev.get("port", 8009), uuidlib.UUID(dev["uuid"]), dev.get("model"), dev["name"]),
            tries=1, timeout=8)
        cast.wait(timeout=10)
        _casts[dev["id"]] = cast
    mc = cast.media_controller
    if action == "status":
        st = cast.status
        app = cast.app_display_name or "nothing"
        return f"playing {app}, volume {round((st.volume_level if st else 0) * 100)}%"
    if action == "volume":
        cast.set_volume(pct(value, 50) / 100)
    elif action in ("mute", "unmute"):
        cast.set_volume_muted(action == "mute")
    elif action in ("play", "on"):
        mc.play()
    elif action == "pause":
        mc.pause()
    elif action in ("stop", "off"):
        cast.quit_app()
    else:
        return None
    return "done"


# ── The registry ──────────────────────────────────────────────────────────────
class SmartHome:
    def __init__(self, state_file=STATE_FILE, skip_hosts=()):
        self.state_file = state_file
        self.lock = threading.RLock()
        self.devices, self.names, self.hue_users, self.tuya = {}, {}, {}, {}
        self.hue_bridges = {}       # bridge id -> host
        self.skip_hosts = set(skip_hosts)
        self.last_scan = 0
        self._load()

    # Persistence
    def _load(self):
        try:
            with open(self.state_file) as f:
                d = json.load(f)
            self.devices = d.get("devices", {})
            self.names = d.get("names", {})
            self.hue_users = d.get("hue_users", {})
            self.hue_bridges = d.get("hue_bridges", {})
        except FileNotFoundError:
            pass                        # the first start
        except Exception as e:
            log.warning(f"Couldn't read the list of devices, looking for them again: {e}")

    def _save(self):
        with self.lock:
            data = {"devices": self.devices, "names": self.names,
                    "hue_users": self.hue_users, "hue_bridges": self.hue_bridges}
        os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
        tmp = self.state_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.state_file)

    def add(self, records):
        """Add or refresh devices; returns the names of new ones."""
        new = []
        with self.lock:
            for r in records:
                if r["host"].split(":")[0] in self.skip_hosts:
                    continue
                r["last_seen"] = time.time()
                if r["id"] not in self.devices:
                    new.append(r["name"])
                self.devices[r["id"]] = r
        if records:
            self._save()
        return new

    def name_of(self, dev):
        return self.names.get(dev["id"]) or dev["name"]

    # Background discovery
    def start(self):
        threading.Thread(target=self._scan_loop, daemon=True, name="scan").start()
        threading.Thread(target=self._tuya_listener, daemon=True, name="tuya").start()
        try:
            self._start_mdns()
        except Exception as e:
            print(f"[smarthome] mDNS unavailable: {e}", file=sys.stderr, flush=True)

    def _scan_loop(self):
        while True:
            try:
                self.scan()
            except Exception as e:
                print(f"[smarthome] scan failed: {e}", file=sys.stderr, flush=True)
            time.sleep(SCAN_EVERY)

    def scan(self):
        """A full scan. Returns the names of devices found for the first time."""
        new = []
        hosts = self._lan_hosts()
        with cf.ThreadPoolExecutor(32) as ex:
            for recs in ex.map(probe_http, [h for h in hosts if _port_open(h, 80)]):
                new += self.add(recs)
        new += self.add(discover_yeelight())
        new += self.add(discover_kasa())
        new += self._refresh_hue()
        self.last_scan = time.time()
        return new

    def _lan_hosts(self):
        """Every host on the Pi's /24 that answers, via a ping sweep and the ARP table."""
        me = _my_ip()
        if not me:
            return []
        net = ipaddress.ip_network(f"{me}/24", strict=False)
        def ping(ip):
            subprocess.run(["ping", "-c1", "-W1", str(ip)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with cf.ThreadPoolExecutor(64) as ex:
            list(ex.map(ping, net.hosts()))
        hosts = []
        try:
            for line in open("/proc/net/arp").read().splitlines()[1:]:
                p = line.split()
                if p[2] != "0x0" and p[0] != me and ipaddress.ip_address(p[0]) in net:
                    hosts.append(p[0])
        except OSError as e:
            log.warning(f"Couldn't see who is on the Wi-Fi: {e}")
        return [h for h in hosts if h not in self.skip_hosts]

    def _refresh_hue(self):
        new = []
        for bid, host in list(self.hue_bridges.items()):
            user = self.hue_users.get(bid)
            if not user:
                try:
                    user = hue_pair(host)
                except Exception:
                    user = None
                if user:
                    self.hue_users[bid] = user
                    self._save()
            if user:
                try:
                    new += self.add(hue_devices(bid, host, user))
                except Exception as e:
                    once(log, f"The Hue bridge at {host} didn't answer: {e}")
        return new

    def _start_mdns(self):
        from zeroconf import ServiceBrowser, Zeroconf
        self._zc = Zeroconf()
        hub = self

        class Listener:
            def add_service(self, zc, type_, name):
                threading.Thread(target=hub._on_mdns, args=(zc, type_, name), daemon=True).start()

            def update_service(self, zc, type_, name):
                pass

            def remove_service(self, zc, type_, name):
                pass

        self._browsers = [ServiceBrowser(self._zc, t, Listener()) for t in
                          ("_shelly._tcp.local.", "_http._tcp.local.", "_wled._tcp.local.",
                           "_hue._tcp.local.", "_googlecast._tcp.local.")]

    def _on_mdns(self, zc, type_, name):
        info = zc.get_service_info(type_, name, 3000)
        if not info or not info.addresses:
            return
        host = socket.inet_ntoa(info.addresses[0])
        props = {k.decode(errors="ignore"): (v or b"").decode(errors="ignore")
                 for k, v in (info.properties or {}).items()}
        if host in self.skip_hosts:
            return
        if type_.startswith("_googlecast"):
            if props.get("id"):
                self.add([{"id": f"cast:{props['id']}", "kind": "cast", "host": host, "port": info.port,
                           "type": SPEAKER, "uuid": str(uuidlib.UUID(props["id"])),
                           "name": props.get("fn") or "Chromecast", "model": props.get("md", "")}])
        elif type_.startswith("_hue"):
            bid = props.get("bridgeid") or host
            self.hue_bridges[bid] = host
            self._save()
            self._refresh_hue()
        elif type_.startswith("_http") and not re.match(r"(?i)shelly|wled|tasmota", name):
            return   # printers, routers…: the full scan still looks at them
        else:
            port = f":{info.port}" if info.port and info.port != 80 else ""
            self.add(probe_http(host + port))

    def _tuya_listener(self):
        """Tuya devices broadcast on UDP 6666/6667; note where they are."""
        socks = []
        for port in (6666, 6667):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("", port))
                s.settimeout(1)
                socks.append(s)
            except OSError as e:
                log.warning(f"Can't listen for Tuya devices on port {port}: {e}")
        while socks:
            for s in socks:
                try:
                    _, addr = s.recvfrom(2048)
                    self.tuya[addr[0]] = time.time()
                except (socket.timeout, OSError):
                    pass                # nothing said this second

    # Finding a device by what the owner said
    def find(self, said):
        """(devices, message): what `said` refers to, or why it's unclear."""
        with self.lock:
            devs = list(self.devices.values())
        if not devs:
            return [], "No smart devices found on the Wi-Fi yet."
        q = norm(said)
        words = set(q.split())
        kind = next((k for k, ws in KIND_WORDS.items() if words & ws), None)
        if words & ALL_WORDS or q in ("", "all"):
            pick = [d for d in devs if kind is None or d["type"] == kind]
            return (pick, "") if pick else ([], f"No {kind or ''} devices found.")
        named = {norm(self.name_of(d)): d for d in devs}
        if q in named:
            return [named[q]], ""
        en = " ".join(SYNONYMS.get(w, w) for w in q.split())
        for query in dict.fromkeys((q, en)):
            # "ضو الصالون" for a device named "الصالون", or the other way round
            rest = " ".join(w for w in query.split()
                            if not any(w in ws for ws in KIND_WORDS.values()) and w not in SYNONYMS.values())
            hits = [d for n, d in named.items()
                    if n and (n in query or (rest and rest in n) or query in n)]
            if len(hits) == 1:
                return hits, ""
            if not hits and query == en:
                # "living room light" vs "Living Room": every word of the name was said
                hits = [d for n, d in named.items() if set(n.split()) <= set(query.split())
                        or set(query.split()) & set(n.split()) - {"light", "plug", "room"}]
                if len(hits) == 1:
                    return hits, ""
            close = difflib.get_close_matches(query, list(named), n=2, cutoff=0.6)
            if len(close) == 1:
                return [named[close[0]]], ""
        typed = [d for d in devs if kind and d["type"] == kind]
        if len(typed) == 1:
            return typed, ""
        options = hits or typed or devs
        return [], (f"Which one? {said!r} could be: " +
                    ", ".join(self.name_of(d) for d in options[:8]) + ".")

    def control(self, said, action, value=""):
        action = (action or "").strip().lower()
        devs, why = self.find(said)
        if not devs:
            return why
        results = []
        for d in devs:
            name = self.name_of(d)
            if d["kind"] == "tuya":
                results.append(f"{name}: needs a Smart Life account link to control")
                continue
            try:
                out = self._act(d, action, value)
            except Exception as e:
                out = f"didn't answer ({type(e).__name__}); it may be off or unplugged"
            if out is None:
                out = f"can't do {action!r}"
            results.append(f"{name}: {out}")
        return "; ".join(results)

    def _act(self, d, action, value):
        k = d["kind"]
        if k in ("shelly1", "shelly2"):
            return _shelly_act(d, action, value)
        if k == "wled":
            return _wled_act(d, action, value)
        if k == "tasmota":
            return _tasmota_act(d, action, value)
        if k == "yeelight":
            return _yeelight_act(d, action, value)
        if k == "kasa":
            return _kasa_act(d, action, value)
        if k == "hue":
            return _hue_act(d, action, value, self.hue_users.get(d["bridge"], ""))
        if k == "cast":
            return _cast_act(d, action, value)
        return None

    def listing(self):
        with self.lock:
            devs = sorted(self.devices.values(), key=lambda d: (d["type"], self.name_of(d)))
        lines = []
        for d in devs:
            lines.append(f"- {self.name_of(d)} ({d['type']}, {d['kind']} {d.get('model', '')}".rstrip() +
                         f", at {d['host']})")
        for host in sorted(self.tuya):
            lines.append(f"- Smart Life / Tuya device at {host} (found, but needs an account link to control)")
        hue_wait = [h for b, h in self.hue_bridges.items() if b not in self.hue_users]
        for host in hue_wait:
            lines.append(f"- Philips Hue bridge at {host}: press its round button, then ask BMO to scan")
        if not lines:
            ago = f"{round((time.time() - self.last_scan) / 60)} min ago" if self.last_scan else "still running"
            return (f"No smart devices on the Wi-Fi (last full scan: {ago}). Supported without setup: "
                    f"Shelly, WLED, Tasmota, Yeelight, TP-Link Kasa, Philips Hue, Chromecast/Nest speakers.")
        return "\n".join(lines)

    def rename(self, said, new_name):
        devs, why = self.find(said)
        if len(devs) != 1:
            return why or "Say which single device to rename."
        old = self.name_of(devs[0])
        self.names[devs[0]["id"]] = new_name.strip()
        self._save()
        return f"Renamed {old} to {new_name.strip()}."


def _port_open(host, port, timeout=0.6):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _my_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))   # no packet is sent; this picks the LAN interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def _skip_hosts():
    """The TV BMO already controls with its TV skill, so the brain doesn't get two ways to it."""
    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
        return {h for h in (cfg.get("adb_tv_ip"), cfg.get("roku_ip"), cfg.get("tv_ip")) if h}
    except Exception:
        return set()


# ── MCP tools ─────────────────────────────────────────────────────────────────
def build_server(home):
    from mcp.server.mcpserver import MCPServer
    server = MCPServer("smarthome")

    @server.tool()
    async def list_devices() -> str:
        """Every smart device BMO has found on the home Wi-Fi (lights, plugs, speakers), with names."""
        return home.listing()

    @server.tool()
    async def control(device: str, action: str, value: str = "") -> str:
        """Control smart devices. device: its name or what the owner called it ('ضو الصالون',
        'the lamp', 'all lights'). action: on, off, toggle, brightness (value 0-100), color
        (value: a colour name or #hex), volume (value 0-100), mute, unmute, play, pause, stop, status."""
        return await asyncio.to_thread(home.control, device, action, value)

    @server.tool()
    async def rename_device(device: str, new_name: str) -> str:
        """Give a device the name the owner wants to call it (in any language)."""
        return await asyncio.to_thread(home.rename, device, new_name)

    @server.tool()
    async def scan_for_devices() -> str:
        """Look for new smart devices on the Wi-Fi now (takes about 15 seconds). Also pairs a
        Philips Hue bridge whose button was just pressed."""
        new = await asyncio.to_thread(home.scan)
        head = f"Found {len(new)} new: {', '.join(new)}." if new else "No new devices."
        return head + "\n" + home.listing()

    return server


if __name__ == "__main__":
    home = SmartHome(skip_hosts=_skip_hosts())
    home.start()
    build_server(home).run()
