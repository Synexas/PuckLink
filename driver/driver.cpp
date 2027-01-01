// SteamVR driver for PuckLink. Shows the trackers that PuckLink receives as Vive Tracker 3.0s.
//
// PuckLink sends it small packets on this computer only (127.0.0.1). All the thinking happens in
// PuckLink: this just adds the devices and passes their poses on.
#include <winsock2.h>
#include <ws2tcpip.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>

#include "openvr_driver.h"

namespace {

constexpr int kPort = 8779;
constexpr int kMaxTrackers = 8;
constexpr ULONGLONG kLostAfterMs = 400;

struct Part { const char *type, *role; };
const Part kParts[kMaxTrackers] = {  // in VRChat's tracker order, as in PuckLink
    {"vive_tracker_waist", "TrackerRole_Waist"},
    {"vive_tracker_chest", "TrackerRole_Chest"},
    {"vive_tracker_left_foot", "TrackerRole_LeftFoot"},
    {"vive_tracker_right_foot", "TrackerRole_RightFoot"},
    {"vive_tracker_left_knee", "TrackerRole_LeftKnee"},
    {"vive_tracker_right_knee", "TrackerRole_RightKnee"},
    {"vive_tracker_left_elbow", "TrackerRole_LeftElbow"},
    {"vive_tracker_right_elbow", "TrackerRole_RightElbow"},
};

#pragma pack(push, 1)
struct Entry {
    uint8_t part;   // 1 to 8
    uint8_t ok;     // tracking right now
    float pos[3];   // metres, SteamVR's raw space
    float rot[4];   // w, x, y, z
};
struct Packet {
    char magic[4];  // "PLV1"
    uint8_t count;
    Entry entries[kMaxTrackers];
};
#pragma pack(pop)

class Tracker : public vr::ITrackedDeviceServerDriver {
public:
    explicit Tracker(int part) : part_(part), serial_("PUCKLINK-" + std::to_string(part + 1)) {
        pose_.qWorldFromDriverRotation.w = pose_.qDriverFromHeadRotation.w = pose_.qRotation.w = 1;
        pose_.result = vr::TrackingResult_Running_OutOfRange;
        pose_.deviceIsConnected = true;
    }

    const std::string &Serial() const { return serial_; }

    vr::EVRInitError Activate(uint32_t id) override {
        id_ = id;
        auto *p = vr::VRProperties();
        const auto c = p->TrackedDeviceToPropertyContainer(id);
        const std::string type = "htc/vive_tracker" + serial_;
        p->SetStringProperty(c, vr::Prop_TrackingSystemName_String, "lighthouse");
        p->SetStringProperty(c, vr::Prop_ManufacturerName_String, "HTC");
        p->SetStringProperty(c, vr::Prop_ModelNumber_String, "VIVE Tracker 3.0 MV");
        p->SetStringProperty(c, vr::Prop_SerialNumber_String, serial_.c_str());
        p->SetStringProperty(c, vr::Prop_RenderModelName_String, "{htc}vr_tracker_vive_3_0");
        p->SetStringProperty(c, vr::Prop_InputProfilePath_String, "{htc}/input/vive_tracker_profile.json");
        p->SetStringProperty(c, vr::Prop_RegisteredDeviceType_String, type.c_str());
        p->SetStringProperty(c, vr::Prop_ControllerType_String, kParts[part_].type);
        p->SetInt32Property(c, vr::Prop_ControllerRoleHint_Int32, vr::TrackedControllerRole_OptOut);
        p->SetUint64Property(c, vr::Prop_CurrentUniverseId_Uint64, 2);
        p->SetBoolProperty(c, vr::Prop_WillDriftInYaw_Bool, false);
        p->SetBoolProperty(c, vr::Prop_DeviceIsWireless_Bool, true);
        p->SetBoolProperty(c, vr::Prop_Identifiable_Bool, false);
        p->SetBoolProperty(c, vr::Prop_NeverTracked_Bool, false);
        vr::VRSettings()->SetString(vr::k_pch_Trackers_Section, ("/devices/" + type).c_str(), kParts[part_].role);
        return vr::VRInitError_None;
    }

    void Deactivate() override { id_ = vr::k_unTrackedDeviceIndexInvalid; }
    void EnterStandby() override {}
    void *GetComponent(const char *) override { return nullptr; }
    void DebugRequest(const char *, char *out, uint32_t size) override { if (size) out[0] = 0; }
    // See build note in driver/build.sh: returning a struct by value differs between compilers.
    vr::DriverPose_t *GetPose(vr::DriverPose_t *out) override { *out = pose_; return out; }

    void Update(const Entry &e, ULONGLONG now) {
        for (int i = 0; i < 3; i++) pose_.vecPosition[i] = e.pos[i];
        pose_.qRotation = {e.rot[0], e.rot[1], e.rot[2], e.rot[3]};
        last_ = now;
        Send(e.ok != 0);
    }

    void CheckLost(ULONGLONG now) {
        if (pose_.poseIsValid && now - last_ > kLostAfterMs) Send(false);
    }

private:
    void Send(bool ok) {
        pose_.poseIsValid = ok;
        pose_.result = ok ? vr::TrackingResult_Running_OK : vr::TrackingResult_Running_OutOfRange;
        if (id_ != vr::k_unTrackedDeviceIndexInvalid)
            vr::VRServerDriverHost()->TrackedDevicePoseUpdated(id_, pose_, sizeof pose_);
    }

    int part_;
    std::string serial_;
    uint32_t id_ = vr::k_unTrackedDeviceIndexInvalid;
    vr::DriverPose_t pose_{};
    ULONGLONG last_ = 0;
};

bool Sane(const Entry &e) {
    if (e.part < 1 || e.part > kMaxTrackers) return false;
    for (float v : e.pos) if (!std::isfinite(v) || std::fabs(v) > 1000) return false;
    float n = 0;
    for (float v : e.rot) { if (!std::isfinite(v)) return false; n += v * v; }
    return n > 0.98f && n < 1.02f;
}

class Provider : public vr::IServerTrackedDeviceProvider {
public:
    vr::EVRInitError Init(vr::IVRDriverContext *context) override {
        VR_INIT_SERVER_DRIVER_CONTEXT(context);
        WSADATA data;
        if (WSAStartup(MAKEWORD(2, 2), &data) != 0) return vr::VRInitError_None;
        started_ = true;
        sock_ = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        sockaddr_in at{};
        at.sin_family = AF_INET;
        at.sin_port = htons(kPort);
        at.sin_addr.s_addr = htonl(INADDR_LOOPBACK);  // never reachable from another computer
        u_long nonblocking = 1;
        if (sock_ == INVALID_SOCKET || ioctlsocket(sock_, FIONBIO, &nonblocking) != 0 ||
            bind(sock_, reinterpret_cast<sockaddr *>(&at), sizeof at) != 0) {
            vr::VRDriverLog()->Log("pucklink: couldn't open its port, so no trackers will appear\n");
            CloseSocket();
        }
        return vr::VRInitError_None;
    }

    void Cleanup() override {
        CloseSocket();
        if (started_) WSACleanup();
        started_ = false;
        VR_CLEANUP_SERVER_DRIVER_CONTEXT();
    }

    const char *const *GetInterfaceVersions() override { return vr::k_InterfaceVersions; }
    bool ShouldBlockStandbyMode() override { return false; }
    void EnterStandby() override {}
    void LeaveStandby() override {}

    void RunFrame() override {
        if (sock_ == INVALID_SOCKET) return;
        const ULONGLONG now = GetTickCount64();
        for (int i = 0; i < 64; i++) {  // enough to catch up, never enough to stall SteamVR
            Packet p;
            sockaddr_in from{};
            int from_size = sizeof from;
            const int n = recvfrom(sock_, reinterpret_cast<char *>(&p), sizeof p, 0,
                                   reinterpret_cast<sockaddr *>(&from), &from_size);
            if (n < 0) {
                if (WSAGetLastError() == WSAEWOULDBLOCK) break;
                continue;  // oversized packets, and replies to a PuckLink that has closed
            }
            if (n < 5 || std::memcmp(p.magic, "PLV1", 4) != 0 || p.count > kMaxTrackers ||
                n != 5 + p.count * static_cast<int>(sizeof(Entry))) continue;
            for (int k = 0; k < p.count; k++) {
                if (!Sane(p.entries[k])) continue;
                Tracker *&t = trackers_[p.entries[k].part - 1];
                if (!t) {  // kept until SteamVR closes: it has no way to take a device away
                    t = new Tracker(p.entries[k].part - 1);
                    vr::VRServerDriverHost()->TrackedDeviceAdded(t->Serial().c_str(),
                                                                vr::TrackedDeviceClass_GenericTracker, t);
                }
                t->Update(p.entries[k], now);
            }
            if (now - replied_ > 500) {  // lets PuckLink show that SteamVR is listening
                replied_ = now;
                sendto(sock_, "PLOK", 4, 0, reinterpret_cast<sockaddr *>(&from), from_size);
            }
        }
        for (Tracker *t : trackers_) if (t) t->CheckLost(now);
    }

private:
    void CloseSocket() {
        if (sock_ != INVALID_SOCKET) closesocket(sock_);
        sock_ = INVALID_SOCKET;
    }

    SOCKET sock_ = INVALID_SOCKET;
    bool started_ = false;
    Tracker *trackers_[kMaxTrackers] = {};
    ULONGLONG replied_ = 0;
};

Provider provider;

}  // namespace

extern "C" __declspec(dllexport) void *HmdDriverFactory(const char *name, int *error) {
    if (std::strcmp(name, vr::IServerTrackedDeviceProvider_Version) == 0) return &provider;
    if (error) *error = vr::VRInitError_Init_InterfaceNotFound;
    return nullptr;
}
