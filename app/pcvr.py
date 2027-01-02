"""PC only: reads the headset and controllers from SteamVR, for the laptop. VRChat isn't involved, so there is
no prompt to accept. It only looks. It never starts SteamVR and adds nothing to it."""
import threading
import time


class PCVR:
    def __init__(self, to_unity, unity_euler, on_poses, log=lambda text: None):
        self.to_unity, self.unity_euler, self.on_poses, self.log = to_unity, unity_euler, on_poses, log
        self.vr, self.retry, self.seen = None, 0, 0
        self.running = True
        threading.Thread(target=self._loop, daemon=True).start()

    def close(self):
        self.running = False

    def fresh(self):
        return time.monotonic() - self.seen < 2

    def _loop(self):
        while self.running:
            try:
                self._poll()
            except Exception as e:
                self.log(f"SteamVR on this PC: {type(e).__name__}: {e}")
                self._drop(5)
            time.sleep(1 / 72 if self.vr else 0.5)
        self._drop(0)

    def _drop(self, wait):
        if self.vr is not None:
            import openvr
            self.vr = None
            openvr.shutdown()
        self.retry = time.monotonic() + wait

    def _poll(self):
        import openvr
        if self.vr is None:
            if time.monotonic() < self.retry:
                return
            try:
                self.vr = openvr.init(openvr.VRApplication_Background)
            except openvr.OpenVRError:
                self.retry = time.monotonic() + 3
                return
        event = openvr.VREvent_t()
        while self.vr.pollNextEvent(event):
            if event.eventType == openvr.VREvent_Quit:
                self.vr.acknowledgeQuit_Exiting()
                self._drop(5)
                return
        poses = (openvr.TrackedDevicePose_t * openvr.k_unMaxTrackedDeviceCount)()
        self.vr.getDeviceToAbsoluteTrackingPose(openvr.TrackingUniverseRawAndUncalibrated, 0, poses)
        which = {"head": openvr.k_unTrackedDeviceIndex_Hmd,
                 "left": self.vr.getTrackedDeviceIndexForControllerRole(openvr.TrackedControllerRole_LeftHand),
                 "right": self.vr.getTrackedDeviceIndexForControllerRole(openvr.TrackedControllerRole_RightHand)}
        out = {}
        for name, i in which.items():
            if i < openvr.k_unMaxTrackedDeviceCount:
                p = poses[i]
                if p.bPoseIsValid and p.bDeviceIsConnected and p.eTrackingResult == openvr.TrackingResult_Running_OK:
                    m = p.mDeviceToAbsoluteTracking
                    pos, rot = self.to_unity([[m[r][c] for c in range(4)] for r in range(3)])
                    out[name] = [*pos, *self.unity_euler(rot)]
        if "head" in out:
            self.seen = time.monotonic()
            self.on_poses(out, True)
