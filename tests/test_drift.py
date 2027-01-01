"""Drift correction against a simulated person, plus the OSCQuery listener."""
import math, random, sys, time, json, socket, struct, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from drift import Drift, unity_matrix, NECK
from vec import Mat, Vec, rot_y
import headset as H

def run(drift_at, minutes, walk, seed=1, jump=None, stance=(.02, -.03), world=lambda t: (0, 0), lean=True):
    """drift_at(t) -> (deg, x, z): how far tracker space has crept. Returns final leg error and the Drift."""
    rnd = random.Random(seed); hz = 20; space = rot_y(70); where = Vec(3, 0, -2)
    def head(x, z, yaw, look, pitch, dy=0, extra=(0, 0)):
        r = unity_matrix(pitch, yaw + look, 0)
        neck = Vec(x, 1.45 + dy, z)
        p = neck - r @ NECK
        return space @ (p + Vec(extra[0], 0, extra[1])) + where, space @ r
    d = Drift(head(0, 0, 0, 0, 0), 1.7)
    x = z = yaw = look = pitch = 0.0; tx = tz = tyaw = 0.0; worst = 0; lx = lz = 0
    for i in range(int(minutes * 60 * hz)):
        t = i / hz
        if i % (hz * 4) == 0:
            if walk: tx, tz = rnd.uniform(-1, 1), rnd.uniform(-1, 1)
            tyaw = rnd.uniform(-150, 150) if walk else rnd.uniform(-50, 50); look = rnd.uniform(-40, 40); pitch = rnd.uniform(-20, 35)
            lx, lz = (rnd.gauss(0, .03), rnd.gauss(0, .03)) if lean else (0, 0)
        v = .8 / hz; dist = math.hypot(tx - x, tz - z)
        if dist > v: x += (tx - x) / dist * v; z += (tz - z) / dist * v
        yaw += max(-4, min(4, tyaw - yaw))
        s = rot_y(yaw) @ Vec(stance[0] + lx, 0, stance[1] + lz)  # the neck isn't exactly over the hips
        h = head(x + s[0], z + s[2], yaw, look, pitch, extra=world(t))
        if jump and t > jump[0]: h = (h[0] + Vec(*jump[1]), h[1])
        a, ox, oz = drift_at(t)
        r = rot_y(a)
        true = Vec(x, .9, z); seen = r @ true + Vec(ox, 0, oz)
        d.update(t, h, {"hip": (seen, r @ rot_y(yaw))}, 1 / hz)
        fixed, _ = d.apply(seen, r @ rot_y(yaw))
        worst = (fixed - true).length()
    return worst, d

none, _ = run(lambda t: (0, 0, 0), 12, True); print("no drift, error it adds: %.1f cm" % (none * 100)); assert none < .03
e, d = run(lambda t: (0, .10 * min(t / 900, 1), -.06 * min(t / 900, 1)), 20, False); print("10 cm creep, standing: %.1f cm" % (e * 100), d.describe()); assert e < .05
for seed in range(4):
    f = lambda t: (5 * min(t / 900, 1), .08 * min(t / 900, 1), .1 * min(t / 900, 1))
    e, d = run(f, 20, True, seed); print("5 deg + 13 cm creep, moving: %.1f cm, %.1f deg" % (e * 100, d.turn)); assert e < .05 and abs(d.turn + 5) < 1.5
e, d = run(lambda t: (0, 0, 0), 6, True, jump=(200, (1.5, 0, 0))); print(d.describe()); assert d.lost and math.hypot(d.x, d.z) < .05
# if a joystick move ever did show up in the headset position, legs must not be dragged after it
e, d = run(lambda t: (0, 0, 0), 6, True, world=lambda t: (max(0, t - 200) * 1.5, 0)); print(d.describe(), "%.1f cm" % (e * 100)); assert e < .05
e, d = run(lambda t: (0, 0, 0), 6, True, world=lambda t: (.3 if t > 200 else 0, 0)); print(d.describe(), "%.1f cm" % (e * 100)); assert d.lost and e < .05
# crouching and lying down are ignored
d = Drift((Vec(0, 1.6, 0), Mat([[1,0,0],[0,1,0],[0,0,1]])), 1.7)
for i in range(4000): d.update(i * .1, (Vec(.5, .9, 0), unity_matrix(0, 0, 0)), {"hip": (Vec(0, .5, 0), rot_y(0))}, .1)
assert not d.learned and d.x == 0

# OSC parsing survives junk
def pad(b): return b + b"\0" * (4 - len(b) % 4)
msg = pad(H.PARTS["head"].encode()) + pad(b",ffffff") + struct.pack(">6f", 1, 1.6, 2, 10, 20, 0)
bundle = b"#bundle\0" + b"\0" * 8 + struct.pack(">i", len(msg)) + msg
assert H.read_poses(msg)["head"][1] > 1.59 and H.read_poses(bundle)["head"][0] == 1
assert not H.read_poses(msg[:-8]) and not H.read_poses(pad(H.PARTS["head"].encode()) + pad(b",ffffff") + struct.pack(">6f", math.nan, 0, 0, 0, 0, 0))
rnd = random.Random(2)
for _ in range(20000):
    b = bytearray(bundle); [b.__setitem__(rnd.randrange(len(b)), rnd.randrange(256)) for _ in range(rnd.randrange(1, 9))]
    H.read_poses(bytes(b[:rnd.randrange(len(b) + 1)]))
# a stand-in for VRChat: discover us by mDNS, read HOST_INFO, send the pose
from zeroconf import Zeroconf, ServiceBrowser
def own():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8", 9)); return [s.getsockname()[0]]
got = []; hs = H.Headset(own, got.append, lambda ip: ip in own())
found = []
class L:
    def add_service(self, z, kind, name): found.append(z.get_service_info(kind, name))
    def update_service(self, *a): pass
    def remove_service(self, *a): pass
z = Zeroconf(interfaces=own()); ServiceBrowser(z, ["_oscjson._tcp.local.", "_osc._udp.local."], L())
end = time.time() + 8
while len([f for f in found if f]) < 2 and time.time() < end: time.sleep(.1)
info = next(f for f in found if "_oscjson" in f.type); ip = socket.inet_ntoa(info.addresses[0])
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
host = json.load(op.open(f"http://{ip}:{info.port}/?HOST_INFO")); root = json.load(op.open(f"http://{ip}:{info.port}/"))
assert root["CONTENTS"]["tracking"]["CONTENTS"]["vrsystem"]["CONTENTS"]["head"]["CONTENTS"]["pose"]["TYPE"] == "ffffff"
socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(bundle, (host["OSC_IP"], host["OSC_PORT"])); time.sleep(.4)
assert got and got[0]["head"][1] > 1.59, got; print(host["NAME"], hs.describe()); hs.close()
# finding a headset: an announcement named like VRChat's, from another address
from zeroconf import ServiceInfo
z.register_service(ServiceInfo("_oscjson._tcp.local.", "VRChat-Client-AB12._oscjson._tcp.local.", port=9001, addresses=[socket.inet_aton("10.1.2.3")], server="vrcq.local."))
assert H.find_vrchat(own()) == ["10.1.2.3"]; z.close()
print("DRIFT OK")
