"""Direct laptop -> PC connection, even when they are on different Wi-Fi networks.

Both sides know a pairing code. They swap encrypted addresses through ntfy.sh (a free public
message service), then talk directly over UDP by "hole punching". Tracker data never goes through
ntfy.sh, and everything on the wire is encrypted and authenticated with keys made from the code.
"""
import base64
import hashlib
import hmac
import json
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.request

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # no I, L, O or U, so it can't be misread
RENDEZVOUS = "https://ntfy.sh"
STUN = [("stun.cloudflare.com", 3478), ("stun.l.google.com", 19302)]
COOKIE = 0x2112A442
PING, FRAME = b"p", b"f"


def web_trust():
    """Windows' own certificates (so antivirus and school proxies work) plus a bundled set,
    because a fresh Windows install may not have fetched the one ntfy.sh needs yet."""
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        pass
    return context


def new_code():
    c = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return "-".join(c[i:i + 4] for i in (0, 4, 8))


def tidy_code(text):
    c = "".join(ch for ch in str(text).upper() if ch.isalnum())
    c = c.replace("O", "0").replace("I", "1").replace("L", "1")
    if not c:
        return ""
    if len(c) != 12 or any(ch not in ALPHABET for ch in c):
        raise ValueError("The PC code has 12 letters and numbers, like 7KQ2-M9XD-4TRA")
    return "-".join(c[i:i + 4] for i in (0, 4, 8))


def clean_name(text):
    return "".join(ch for ch in str(text) if ch.isprintable())[:40].strip()


def seal(key, nonce, data):
    """Encrypt then authenticate. A (key, nonce) pair must never be reused."""
    stream = hashlib.shake_256(b"enc" + key + nonce).digest(len(data))
    body = nonce + bytes(a ^ b for a, b in zip(data, stream))
    return body + hmac.new(key, b"mac" + body, hashlib.sha256).digest()[:16]


def unseal(key, box, nonce_len):
    """-> (nonce, data), or None if it wasn't made with this key."""
    if len(box) < nonce_len + 16:
        return None
    body, tag = box[:-16], box[-16:]
    if not hmac.compare_digest(tag, hmac.new(key, b"mac" + body, hashlib.sha256).digest()[:16]):
        return None
    nonce, data = body[:nonce_len], body[nonce_len:]
    stream = hashlib.shake_256(b"enc" + key + nonce).digest(len(data))
    return nonce, bytes(a ^ b for a, b in zip(data, stream))


def own_ips():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 9))  # sends nothing, only picks the network card
        return [s.getsockname()[0]]
    except OSError:
        return []
    finally:
        s.close()


class Ntfy:
    """Tiny publish/subscribe client."""

    def __init__(self, topic, base=RENDEZVOUS):
        self.url = f"{base}/{topic}"
        self.trust = web_trust()

    def publish(self, text):
        urllib.request.urlopen(urllib.request.Request(self.url, data=text.encode()), timeout=10,
                               context=self.trust).close()

    def listen(self):
        with urllib.request.urlopen(f"{self.url}/json?since=30s", timeout=120,
                                    context=self.trust) as r:
            for line in r:
                if line.strip():
                    m = json.loads(line)
                    if m.get("event") == "message":
                        yield m.get("message", "")


class Link:
    """role 'laptop' sends frames, role 'pc' receives them through on_frame(bytes)."""

    def __init__(self, role, code, on_frame=None, sock=None, board=None, ips=None, stun=STUN, name=None):
        self.name = clean_name(name or socket.gethostname())
        self.peer_name = ""
        self.role, self.on_frame, self.stun = role, on_frame, stun
        self.key = hashlib.scrypt(tidy_code(code).encode(), salt=b"vive-to-quest link v1",
                                  n=2 ** 14, r=8, p=1, dklen=32)
        self.board = board or Ntfy("v2q" + hmac.new(self.key, b"topic", hashlib.sha256).hexdigest()[:32])
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("0.0.0.0", 0))
        sock.settimeout(0.2)
        self.sock = sock
        self.ips = own_ips if ips is None else ips
        self.lock = threading.RLock()
        self.me = secrets.token_hex(8)       # laptop: new for every attempt. pc: new for every laptop session
        self.other = None
        self.session = None
        self.peer = None
        self.candidates = []
        self.heard = 0
        self.counter = self.seen = 0
        self.stun_ids, self.public = {}, []
        self.status = "Connecting to the PC" if role == "laptop" else "Waiting for the laptop"
        self.problem = ""
        self.blocked = False
        self.running = True
        for job in (self._read, self._pings, self._listen, *([self._call] if role == "laptop" else [])):
            threading.Thread(target=job, daemon=True).start()

    # -- public
    @property
    def connected(self):
        return self.peer is not None and time.monotonic() - self.heard < 6

    def describe(self):
        if self.connected:
            return "Connected to " + (self.peer_name or ("the PC" if self.role == "laptop" else "the laptop"))
        return self.status + (f" ({self.problem})" if self.problem else "")

    def send_frame(self, messages):
        if self.connected:
            self._send(FRAME + b"".join(struct.pack(">H", len(m)) + m for m in messages), self.peer)

    def close(self):
        self.running = False
        self.sock.close()

    # -- finding each other
    def _addresses(self):
        """Our local address, plus the one the internet sees (asked fresh, so the router's hole is open)."""
        with self.lock:
            self.stun_ids, self.public = {}, []
        for server in self.stun:
            try:
                addr = (socket.gethostbyname(server[0]), server[1])
                tid = secrets.token_bytes(12)
                with self.lock:
                    self.stun_ids[tid] = addr
                self.sock.sendto(struct.pack(">HHI", 1, 0, COOKIE) + tid, addr)
            except OSError:
                pass
        end = time.monotonic() + 1.5
        while time.monotonic() < end and len(self.public) < len(self.stun):
            time.sleep(0.05)
        port = self.sock.getsockname()[1]
        found = [[ip, port] for ip in self.ips()] + [list(p) for p in self.public]
        return [a for i, a in enumerate(found) if a not in found[:i]]

    def _publish(self, **msg):
        msg.update(name=self.name, role=self.role, id=self.me, at=self._addresses())
        box = seal(self.key, secrets.token_bytes(16), json.dumps(msg).encode())
        self.board.publish(base64.b64encode(box).decode())

    def _start(self, laptop_id, pc_id):
        """Fresh keys for every session, so old packets can't be replayed."""
        self.session = hmac.new(self.key, f"{laptop_id}|{pc_id}".encode(), hashlib.sha256).digest()
        self.peer, self.counter, self.seen = None, 0, 0

    def _listen(self):
        while self.running:
            try:
                for text in self.board.listen():
                    if not self.running:
                        return
                    self._hear(text)
                self.problem = ""
            except Exception as e:
                self.problem = f"can't reach the pairing service, is the internet working? {type(e).__name__}"
            time.sleep(3)

    def _hear(self, text):
        try:
            opened = unseal(self.key, base64.b64decode(text), 16)
            if not opened:
                return
            m = json.loads(opened[1])
            places = [(str(ip), int(port)) for ip, port in m["at"]][:8]
        except (ValueError, KeyError, TypeError):
            return
        if m.get("role") == self.role:
            return
        if self.role == "pc" or m.get("to") == self.me:
            self.peer_name = clean_name(m.get("name", ""))
        if self.role == "pc":
            with self.lock:
                if m["id"] != self.other:
                    self.other, self.me = m["id"], secrets.token_hex(8)
                    self._start(self.other, self.me)
                self.candidates = places
            self.status = "Found the laptop, connecting"
            self._publish(to=self.other)
        elif m.get("to") == self.me:
            with self.lock:
                if m["id"] != self.other or self.session is None:
                    self.other = m["id"]
                    self._start(self.me, self.other)
                self.candidates = places
            if not self.blocked:
                self.status = "Found the PC, connecting"

    def _call(self):
        """Laptop only: keep asking for the PC until connected, and again if it drops."""
        tries = 0
        while self.running:
            if self.connected:
                tries, self.blocked = 0, False
                time.sleep(0.5)
                continue
            with self.lock:
                self.me, self.other, self.session, self.peer = secrets.token_hex(8), None, None, None
            try:
                self._publish()
                self.problem = ""
            except Exception as e:
                self.problem = f"can't reach the pairing service, is the internet working? {type(e).__name__}"
            tries += 1
            end = time.monotonic() + (15 if tries < 8 else 60)
            while self.running and not self.connected and time.monotonic() < end:
                time.sleep(0.1)
            if not self.connected:
                self.blocked = bool(self.other)
                self.status = ("Found the PC, but a router is blocking the direct connection"
                               if self.other else "Can't find the PC. Is the app open there, with this same code?")

    # -- packets
    def _send(self, data, *places):
        with self.lock:
            if self.session is None:
                return
            for place in places:
                self.counter += 1
                nonce = (b"L" if self.role == "laptop" else b"P") + struct.pack(">Q", self.counter)
                try:
                    self.sock.sendto(seal(self.session, nonce, data), tuple(place))
                except OSError:
                    pass

    def _pings(self):
        while self.running:
            if self.session is not None:
                if self.connected:
                    self._send(PING, self.peer)
                    time.sleep(1)
                    continue
                self._send(PING, *self.candidates)
            time.sleep(0.25)

    def _read(self):
        expect = b"P" if self.role == "laptop" else b"L"
        while self.running:
            try:
                data, addr = self.sock.recvfrom(4096)
            except OSError:  # timeouts, and Windows reporting an unreachable port
                continue
            if self._stun_reply(data):
                continue
            with self.lock:
                opened = self.session and unseal(self.session, data, 9)
                if not opened or opened[0][:1] != expect:
                    continue
                n = struct.unpack(">Q", opened[0][1:])[0]
                if n <= self.seen:
                    continue  # late or repeated
                self.seen = n
                fresh = not self.connected
                self.heard = time.monotonic()
                if fresh:
                    self.peer = addr
                elif self.role == "pc":
                    self.peer = addr  # follow the laptop if its address changes
            if fresh:
                self._send(PING, addr)
            kind, body = opened[1][:1], opened[1][1:]
            if kind == FRAME and self.on_frame:
                self.on_frame(body)

    def _stun_reply(self, d):
        if len(d) < 20 or d[:2] != b"\x01\x01" or struct.unpack(">I", d[4:8])[0] != COOKIE:
            return False
        with self.lock:
            if self.stun_ids.pop(d[8:20], None) is None:
                return True
            i = 20
            while i + 4 <= len(d):
                kind, size = struct.unpack(">HH", d[i:i + 4])
                v = d[i + 4:i + 4 + size]
                if kind == 0x20 and size == 8 and v[1] == 1:
                    port = struct.unpack(">H", v[2:4])[0] ^ (COOKIE >> 16)
                    ip = socket.inet_ntoa(struct.pack(">I", struct.unpack(">I", v[4:8])[0] ^ COOKIE))
                    self.public.append((ip, port))
                i += 4 + size + (-size % 4)
        return True


def split_frame(body, also=None):
    """-> the OSC tracker messages in a frame, plus `also` exactly. Anything else is dropped."""
    out, i = [], 0
    while i + 2 <= len(body) and len(out) < 32:
        n = struct.unpack(">H", body[i:i + 2])[0]
        m = body[i + 2:i + 2 + n]
        if len(m) == n and (m.startswith((b"/tracking/trackers/", b"/pucklink/")) or m == also):
            out.append(m)
        i += 2 + n
    return out
