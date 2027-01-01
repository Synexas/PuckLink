"""Receives the headset's and hands' positions from VRChat.

VRChat only sends it to apps that announce themselves with OSCQuery: two mDNS services plus a small
JSON server listing the addresses they want. The player then has to accept a prompt in VRChat.
"""
import json
import math
import secrets
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = "/tracking/vrsystem"
PARTS = {"head": f"{BASE}/head/pose", "left": f"{BASE}/leftwrist/pose", "right": f"{BASE}/rightwrist/pose"}
NAMES = {address: part for part, address in PARTS.items()}


def osc_messages(data, depth=0):
    """Yields (address, [floats]) from an OSC packet, looking inside bundles. Skips anything odd."""
    if data[:8] == b"#bundle\0" and depth < 4:
        i = 16
        while i + 4 <= len(data):
            n = struct.unpack(">i", data[i:i + 4])[0]
            if n <= 0 or i + 4 + n > len(data):
                return
            yield from osc_messages(data[i + 4:i + 4 + n], depth + 1)
            i += 4 + n
        return
    end = data.find(b"\0")
    if end < 1 or data[:1] != b"/":
        return
    tags = (end // 4 + 1) * 4
    tend = data.find(b"\0", tags)
    if tend < 0 or data[tags:tags + 1] != b",":
        return
    kinds, body = data[tags + 1:tend], data[(tend // 4 + 1) * 4:]
    if kinds and set(kinds) == {ord("f")} and len(body) >= 4 * len(kinds):
        yield data[:end].decode("ascii", "replace"), list(struct.unpack(f">{len(kinds)}f", body[:4 * len(kinds)]))


def read_poses(data):
    """-> part -> six sensible numbers (position in metres, Euler degrees), for head, left and right."""
    found = {}
    for address, v in osc_messages(data):
        if address in NAMES and len(v) == 6 and all(map(math.isfinite, v)) \
                and max(map(abs, v[:3])) < 1000 and max(map(abs, v[3:])) <= 720:
            found[NAMES[address]] = v
    return found


def tree(path="/"):
    def node(full, **more):
        return {"FULL_PATH": full, "ACCESS": 0, **more}
    def leaf(full, kind):
        return {"FULL_PATH": full, "ACCESS": 2, "TYPE": kind}
    parts = {p: node(f"{BASE}/{p}", CONTENTS={"pose": leaf(f"{BASE}/{p}/pose", "ffffff")})
             for p in ("head", "leftwrist", "rightwrist")}
    here = node("/", DESCRIPTION="PuckLink", CONTENTS={
        "tracking": node("/tracking", CONTENTS={"vrsystem": node(BASE, CONTENTS=parts)})})
    for part in filter(None, path.split("/")):
        here = here.get("CONTENTS", {}).get(part)
        if here is None:
            return None
    return here


def find_vrchat(ips, seconds=4):
    """Looks for devices on this network running VRChat with OSC on. -> their addresses."""
    from zeroconf import ServiceBrowser, Zeroconf
    found = []

    class Listener:
        def add_service(self, zc, kind, name):
            if "vrchat" in name.lower():
                info = zc.get_service_info(kind, name, 2000)
                for raw in info.addresses if info else []:
                    ip = socket.inet_ntoa(raw) if len(raw) == 4 else "127."
                    if not ip.startswith("127.") and ip not in found:
                        found.append(ip)

        def update_service(self, *a):
            pass

        remove_service = update_service

    zc = Zeroconf(interfaces=ips)
    try:
        ServiceBrowser(zc, ["_oscjson._tcp.local.", "_osc._udp.local."], Listener())
        end = time.monotonic() + seconds
        while time.monotonic() < end and not any(ip not in ips for ip in found):
            time.sleep(0.1)
    finally:
        zc.close()
    return [ip for ip in found if ip not in ips]


class Headset:
    """Announces PuckLink to VRChat and calls on_poses(part -> six floats) as they arrive."""

    def __init__(self, ips, on_poses, trusted, log=lambda text: None):
        self.ips, self.on_poses, self.trusted, self.log = ips, on_poses, trusted, log
        self.running = True
        self.found = False       # VRChat has asked who we are
        self.heard = 0
        self.problem = ""
        self.again = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", 0))
        self.sock.settimeout(0.5)
        self.port = self.sock.getsockname()[1]
        self.name = ""
        outer = self

        class Query(BaseHTTPRequestHandler):
            timeout = 5

            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.found = True
                path, _, query = self.path.partition("?")
                if "HOST_INFO" in query:
                    me = self.connection.getsockname()[0]
                    body = {"NAME": outer.name, "OSC_IP": me, "OSC_PORT": outer.port, "OSC_TRANSPORT": "UDP",
                            "EXTENSIONS": {"ACCESS": True, "CLIPMODE": False, "RANGE": False, "TYPE": True,
                                           "VALUE": False, "DESCRIPTION": True}}
                else:
                    body = tree(path)
                text = json.dumps(body or {"ERROR": "Not found"}).encode()
                self.send_response(200 if body else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(text)))
                self.end_headers()
                self.wfile.write(text)

        self.http = ThreadingHTTPServer(("0.0.0.0", 0), Query)
        self.http.daemon_threads = True
        for job in (self.http.serve_forever, self._read, self._announce):
            threading.Thread(target=job, daemon=True).start()

    def _read(self):
        while self.running:
            try:
                data, addr = self.sock.recvfrom(8192)
            except OSError:
                continue
            if self.trusted(addr[0]):
                poses = read_poses(data)
                if poses:
                    self.heard = time.monotonic()
                    self.on_poses(poses)

    def _announce(self):
        """Announce, and if VRChat never sends anything, announce again under a new name."""
        try:
            from zeroconf import ServiceInfo, Zeroconf
        except ImportError as e:
            self.problem = f"Network discovery isn't available: {e}"
            return
        tries = 0
        while self.running:
            zc, infos = None, []
            self.again.clear()
            self.name = "PuckLink-" + secrets.token_hex(3).upper()
            try:
                ips = self.ips()
                if not ips:
                    raise OSError("no network connection")
                zc = Zeroconf(interfaces=ips)
                for kind, port in (("_oscjson._tcp.local.", self.http.server_port), ("_osc._udp.local.", self.port)):
                    info = ServiceInfo(kind, f"{self.name}.{kind}", port=port, properties={},
                                       addresses=[socket.inet_aton(ip) for ip in ips],
                                       server=f"{self.name}.local.")
                    zc.register_service(info)
                    infos.append(info)
                self.problem = ""
            except Exception as e:
                self.problem = f"Couldn't announce PuckLink on the network: {e}"
                self.log(self.problem)
            tries += 1
            began = time.monotonic()
            while self.running and not self.again.is_set():
                time.sleep(0.25)
                quiet = time.monotonic() - max(began, self.heard)
                if quiet > (15 if tries < 5 else 120):
                    break
            if self.again.is_set() or time.monotonic() - self.heard < 300:
                tries = 0
            if zc:
                try:
                    zc.close()
                except Exception:
                    pass

    def describe(self):
        if self.problem:
            return self.problem
        if time.monotonic() - self.heard < 2:
            return "Receiving your headset's position"
        if self.found:
            return "VRChat found PuckLink. Accept the tracking data prompt in VRChat."
        return "Waiting for VRChat. Turn on OSC there, and allow PuckLink (Python) in Windows Firewall."

    def close(self):
        self.running = False
        self.again.set()
        self.http.shutdown()
        self.http.server_close()
        self.sock.close()
