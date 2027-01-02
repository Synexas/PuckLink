import sys,json,time,socket,threading,urllib.request,urllib.error,tempfile,struct
from pathlib import Path
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent.parent / 'app'))
import numpy as np, openvr, pucklink as v, steam
from vec import Mat,Vec,mean_rotation
N=lambda m:np.array(m.r) if isinstance(m,Mat) else np.array(list(m))
def svd(a):
    u,_,t=np.linalg.svd(a);return u@np.diag([1,1,np.linalg.det(u@t)])@t
from pythonosc.osc_message import OscMessage
rng=np.random.default_rng(1)
def rx(d):
    a=np.radians(d);c,k=np.cos(a),np.sin(a);return np.array([[1,0,0],[0,c,-k],[0,k,c]])
def rz(d):
    a=np.radians(d);c,k=np.cos(a),np.sin(a);return np.array([[c,-k,0],[k,c,0],[0,0,1]])
ry=lambda d:N(v.rot_y(d))
for i in range(500):
    r=svd(rng.normal(size=(3,3)));x,y,z=v.unity_euler(Mat(r));assert np.allclose(ry(y)@rx(x)@rz(z),r,atol=1e-6)
    near=[r@svd(np.eye(3)+rng.normal(size=(3,3))*.05) for _ in range(20)]
    assert np.allclose(N(mean_rotation([Mat(q) for q in near])),svd(np.mean(near,axis=0)),atol=1e-9)
for x in(90,-90):
    r=ry(30)@rx(x);a=v.unity_euler(Mat(r));assert np.allclose(ry(a[1])@rx(a[0])@rz(a[2]),r,atol=1e-3)
p,r=v.to_unity(np.c_[ry(90),[1,2,-3]].tolist());assert np.allclose(N(p),[1,2,3]) and abs(v.unity_euler(r)[1]+90)<1e-6
cfg=dict(v.DEFAULTS);G=cfg['nudge']
for yaw in range(0,360,45):
    W=ry(yaw);off=rng.normal(size=3)*3
    M={k:svd(rng.normal(size=(3,3))) for k in v.Demo.BODY}
    P={k:(Vec(*(W@np.array(b,float)+off)),Mat(W@M[k])) for k,b in v.Demo.BODY.items()}
    c=v.Calibration(P,cfg);T=ry(90)
    for k,b in v.Demo.BODY.items():
        p,r=c.apply(k,*P[k],G);assert np.allclose(N(r),np.eye(3),atol=1e-9);assert abs(p[1]-v.ROLES[k][1]*1.7)<1e-9 and abs(p[2])<1e-9
        q,r=c.apply(k,Vec(*(W@(T@np.array(b,float)+[0,0,1])+off)),Mat(W@T@M[k]),G)
        assert np.allclose(N(q),T@N(p)+[0,0,1],atol=1e-9);assert abs(v.unity_euler(r)[1]-90)<1e-6
# bad poses
def bad(ch,txt):
    B={k:(Vec(*b),Mat(np.eye(3))) for k,b in v.Demo.BODY.items()};ch(B)
    try:v.Calibration(B,cfg)
    except v.NotReady as e:assert txt in str(e),e
    else:raise SystemExit('no error '+txt)
def dn(B):
    for s,k in((-1,'left_elbow'),(1,'right_elbow')):B[k]=(Vec(s*.25,1.1,0),Mat(np.eye(3)))
bad(dn,"Arms");bad(lambda B:B.update(left_foot=B['right_foot'],right_foot=B['left_foot']),"swapped")
bad(lambda B:[B.pop(k) for k in list(B) if k!='hip'],"pair")
# steamvr setup/undo
d=Path(tempfile.mkdtemp());f=d/'steamvr.vrsettings';orig={"steamvr":{"requireHmd":True,"installID":"1"},"x":{"y":1}};f.write_text(json.dumps(orig))
steam.configure(path=f);steam.configure(path=f);assert steam.configured(f);assert json.loads(f.read_text())["driver_null"]["enable"];steam.configure(True,f);assert json.loads(f.read_text())==orig
# SteamVR source with fake runtime
class VR:
    def pollNextEvent(s,e):return False
    def getFloatTrackedDeviceProperty(s,i,p):return .42
    def getTrackedDeviceClass(s,i):return openvr.TrackedDeviceClass_GenericTracker if i in(1,2) else 0
    def getStringTrackedDeviceProperty(s,i,p):return "LHR-%d"%i if p==openvr.Prop_SerialNumber_String else ("vive_tracker_waist" if i==1 else "vive_tracker_left_foot")
    def getDeviceToAbsoluteTrackingPose(s,o,t,out):
        a=(openvr.TrackedDevicePose_t*64)()
        for i in(1,2):
            a[i].bDeviceIsConnected=True;a[i].bPoseIsValid=i==1;a[i].eTrackingResult=200
            for q in range(3):a[i].mDeviceToAbsoluteTracking[q][q]=1
            a[i].mDeviceToAbsoluteTracking[2][3]=-2
        for i in range(64): out[i]=a[i]
        return out
s=v.SteamVR();s.vr=VR();st,o,h=s.poll();assert h=={"LHR-1":"hip","LHR-2":"left_foot"} and o["LHR-2"] is None and np.allclose(N(o["LHR-1"][0]),[0,0,2]);print(st)
assert s.battery=={"LHR-1":42,"LHR-2":42};print(v.SteamVR().poll()[0])
# end to end over UDP + HTTP
rxs=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);rxs.bind(('127.0.0.1',9000));got=[]
def rd():
    while 1:
        b=rxs.recv(500);m=OscMessage(b);got.append((time.monotonic(),m.address,m.params))
threading.Thread(target=rd,daemon=True).start()
app=v.App(True,d/'c.json');srv=v.ThreadingHTTPServer(('127.0.0.1',8777),v.make_handler(app));threading.Thread(target=srv.serve_forever,daemon=True).start();threading.Thread(target=app.loop,daemon=True).start()
def api(p,b=None,k=None):
    r=urllib.request.Request('http://127.0.0.1:8777'+p,data=None if b is None else json.dumps(b).encode(),headers={'X-Key':k or app.cfg['key']})
    try:return json.load(urllib.request.urlopen(r))
    except urllib.error.HTTPError as e:return e.code,json.load(e)
assert api('/api/state',k='x')[0]==403; assert api('/api/config',{"ip":"nope"})[0]==400; assert api('/api/config',{"height":"nan"})[0]==400
api('/api/config',{"device":"laptop","ip":"127.0.0.1","countdown":3});time.sleep(.3);api('/api/calibrate',{});assert not got
time.sleep(6.5);s=api('/api/state');print(s['message'],s['output'])
head=[g for g in got if 'head' in g[1]];print('head',[(round(g[0]-got[0][0],2),g[1],g[2]) for g in head])
n=[g for g in got if g[1].endswith('/1/position')];print('rate',len(n)/(n[-1][0]-n[0][0]),sorted({g[1] for g in got}))
# quitting: the browser ends, the page says goodbye, or a reload changes its mind
class Proc:
    code = None
    def poll(self): return self.code
def ends(w, limit):
    t = threading.Thread(target=w.watch, daemon=True); t.start(); t.join(limit); return not t.is_alive()
v.time = type("Fast", (), {**{k: getattr(time, k) for k in dir(time) if not k.startswith("_")}, "sleep": staticmethod(lambda s: time.sleep(s / 50))})
w = v.Window(); w.seen("a"); w.browser = Proc(); assert not ends(w, .5); w.browser.code = 0; time.sleep(.3); assert w.opened > 8 and ends(w, .3)
w = v.Window(); w.seen("a"); w.browser = Proc(); w.browser.code = 0; assert not ends(w, .5)  # handed over, still open
w.leaving("a", False); w.seen("b"); assert not ends(w, .5); w.leaving("b", False); w.seen("b"); assert ends(w, .5)
v.time = time
# left running on purpose: a closed window doesn't end it, Quit does
v.time = type("Fast", (), {"sleep": staticmethod(lambda s: time.sleep(s / 50))}); w = v.Window(); w.leaving("a", False)
t = threading.Thread(target=w.watch, args=(lambda: True,), daemon=True); t.start(); t.join(.5); assert t.is_alive(); w.quit = True; t.join(.5); assert not t.is_alive()
v.time = time
# settings: everything survives a restart, one bad value loses only itself
p = d / "keep.json"; a = v.App(True, p); a.update({"device": "laptop", "target": "pc", "height": 1.8, "setup_done": True}); pc = a.cfg["pc_code"]
class Linked: connected = True; peer_name = "Gaming PC"; close = lambda s: None
a.cfg["code"] = "7KQ2-M9XD-4TRA"; a.link = Linked(); a.remember(); a.remember(); a.cfg["code"] = "AAAA-BBBB-CCCC"; a.link.peer_name = "Other"; a.remember()
j = json.loads(p.read_text()); j["foot_height"] = "junk"; j["roles"] = {"A": "hip", "B": "hip"}; p.write_text(json.dumps(j))
b = v.App(True, p); assert b.cfg["code"] == "AAAA-BBBB-CCCC" and b.cfg["pc_code"] == pc and b.cfg["height"] == 1.8 and b.cfg["foot_height"] == .1 and b.cfg["key"] == a.cfg["key"]
assert [x["name"] for x in b.cfg["saved"]] == ["Other", "Gaming PC"], b.cfg["saved"]
p.write_text("{half"); assert v.App(True, p).cfg["height"] == 1.7
# the old driver from 0.3 can be taken out, and only that one
q = d / "openvrpaths.vrpath"; (d / "x" / "pucklink").mkdir(parents=True); steam._paths_file = lambda: q
q.write_text(json.dumps({"external_drivers": ["C:/other/slimevr", str(d / "x" / "pucklink")], "version": 1})); assert steam.has_old_driver()
steam.remove_old_driver(); assert json.loads(q.read_text()) == {"external_drivers": ["C:/other/slimevr"], "version": 1} and not (d / "x" / "pucklink").exists() and not steam.has_old_driver()
print("ALL OK")
