# real pyopenvr wrapper, fake C function table underneath
import sys,ctypes,inspect
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent.parent / 'app'))
import openvr, numpy as np, pucklink as v
print(inspect.getsource(openvr.IVRSystem.pollNextEvent)[-420:])
S=openvr.IVRSystem.__new__(openvr.IVRSystem)
quit_=[0];acked=[]
class T:pass
t=T()
def pose(o,sec,arr,n):
    assert n==64 and arr is not None
    a=ctypes.cast(arr,ctypes.POINTER(openvr.TrackedDevicePose_t))
    for i in(1,2,3):
        a[i].bDeviceIsConnected=True;a[i].bPoseIsValid=True;a[i].eTrackingResult=200 if i!=3 else 101
        for q in range(3):a[i].mDeviceToAbsoluteTracking.m[q][q]=1
        a[i].mDeviceToAbsoluteTracking.m[0][3]=i;a[i].mDeviceToAbsoluteTracking.m[2][3]=-2
def prop(i,p,buf,size,err):
    x=(b"LHR-%d"%i if p==openvr.Prop_SerialNumber_String else {1:b"vive_tracker_waist",2:b"vive_tracker_left_foot",3:b"vive_tracker_right_foot"}[i])+b"\0"
    e=ctypes.cast(err,ctypes.POINTER(ctypes.c_int))
    if buf is None or size<len(x):e[0]=openvr.TrackedProp_BufferTooSmall;return len(x)
    ctypes.memmove(buf,x,len(x));e[0]=0;return len(x)
def ev(e,size):
    if quit_[0]:
        quit_[0]=0;ctypes.cast(e,ctypes.POINTER(openvr.VREvent_t))[0].eventType=openvr.VREvent_Quit;return True
    return False
t.getFloatTrackedDeviceProperty=lambda i,p,e:.5;t.getDeviceToAbsoluteTrackingPose=pose;t.getStringTrackedDeviceProperty=prop;t.pollNextEvent=ev
t.getTrackedDeviceClass=lambda i:3 if i in(1,2,3) else (1 if i==0 else 0)
t.acknowledgeQuit_Exiting=lambda:acked.append(1)
S.function_table=t
assert openvr.TrackedDeviceClass_GenericTracker==3
s=v.SteamVR();s.vr=S
for _ in range(3):st,o,h=s.poll()
print(st,o,h);assert np.allclose(list(o['LHR-2'][0]),[2,0,2]) and o['LHR-3'] is None and h['LHR-1']=='hip'
quit_[0]=1;openvr.shutdown=lambda:None;print(s.poll(),acked);assert acked and s.vr is None
assert s.battery['LHR-1']==50;print('VR OK')
