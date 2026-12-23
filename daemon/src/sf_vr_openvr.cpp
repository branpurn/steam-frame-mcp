#include "sf_vr.hpp"

#include "sf_json.hpp"

#include <openvr.h>

#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <mutex>
#include <sstream>
#include <string>
#include <unistd.h>
#include <vector>

namespace sf {
namespace {

Mat34 from_hmd(const vr::HmdMatrix34_t& in) {
  Mat34 out;
  for (int r = 0; r < 3; ++r) {
    for (int c = 0; c < 4; ++c) {
      out.m[r][c] = in.m[r][c];
    }
  }
  return out;
}

vr::HmdMatrix34_t to_hmd(const Mat34& in) {
  vr::HmdMatrix34_t out;
  for (int r = 0; r < 3; ++r) {
    for (int c = 0; c < 4; ++c) {
      out.m[r][c] = in.m[r][c];
    }
  }
  return out;
}

PoseSample pose_from_matrix(const Mat34& m, bool valid) {
  PoseSample s;
  s.valid = valid;
  s.matrix = m;
  s.position = mat_translation(m);
  s.orientation = mat_to_quat(m);
  return s;
}

const char* transform_type_name(vr::VROverlayTransformType t) {
  switch (t) {
    case vr::VROverlayTransform_Absolute:
      return "Absolute";
    case vr::VROverlayTransform_TrackedDeviceRelative:
      return "TrackedDeviceRelative";
    case vr::VROverlayTransform_TrackedComponent:
      return "TrackedComponent";
    case vr::VROverlayTransform_Cursor:
      return "Cursor";
    case vr::VROverlayTransform_DashboardTab:
      return "DashboardTab";
    case vr::VROverlayTransform_DashboardThumb:
      return "DashboardThumb";
    case vr::VROverlayTransform_Mountable:
      return "Mountable";
    default:
      return "Unknown";
  }
}

std::string run_capture(const std::string& cmd) {
  std::string out;
  FILE* fp = popen(cmd.c_str(), "r");
  if (!fp) return out;
  char buf[512];
  while (fgets(buf, sizeof(buf), fp)) {
    out += buf;
  }
  pclose(fp);
  return out;
}

std::string find_vrcmd() {
  if (const char* env = std::getenv("STEAMVR_VRCMD")) {
    if (access(env, X_OK) == 0) return env;
  }
  const char* candidates[] = {
      "/opt/steamvr/bin/linuxarm64/vrcmd",
      "/opt/steamvr/bin/linux64/vrcmd",
  };
  for (const char* c : candidates) {
    if (access(c, X_OK) == 0) return c;
  }
  return {};
}

std::vector<std::string> parse_vrcmd_overlay_keys(const std::string& listing) {
  std::vector<std::string> keys;
  std::istringstream in(listing);
  std::string line;
  while (std::getline(in, line)) {
    if (line.size() < 3 || line[0] != '\'') continue;
    const auto end = line.find('\'', 1);
    if (end == std::string::npos) continue;
    keys.push_back(line.substr(1, end - 1));
  }
  return keys;
}

std::string default_vrchap_path() {
  if (const char* home = std::getenv("HOME")) {
    return std::string(home) + "/.config/openvr/config/chaperone_info.vrchap";
  }
  return {};
}

class OpenVrBackend : public VrBackend {
 public:
  bool init(std::string* error) override {
    vr::EVRInitError err = vr::VRInitError_None;
    vr::VR_Init(&err, vr::VRApplication_Overlay);
    if (err != vr::VRInitError_None) {
      if (error) {
        *error = vr::VR_GetVRInitErrorAsEnglishDescription(err);
      }
      return false;
    }
    if (!vr::VROverlay() || !vr::VRSystem()) {
      if (error) *error = "OpenVR overlay/system interface unavailable";
      vr::VR_Shutdown();
      return false;
    }
    ready_ = true;
    return true;
  }

  void shutdown() override {
    if (!ready_) return;
    std::lock_guard<std::mutex> lock(mu_);
    for (auto& kv : handles_) {
      vr::VROverlay()->DestroyOverlay(kv.second);
    }
    handles_.clear();
    vr::VR_Shutdown();
    ready_ = false;
  }

  bool ready() const override { return ready_; }
  const char* name() const override { return "openvr"; }

  PoseSample hmd_pose() override {
    vr::TrackedDevicePose_t poses[vr::k_unMaxTrackedDeviceCount];
    vr::VRSystem()->GetDeviceToAbsoluteTrackingPose(vr::TrackingUniverseStanding, 0.f, poses,
                                                    vr::k_unMaxTrackedDeviceCount);
    const auto& hmd = poses[vr::k_unTrackedDeviceIndex_Hmd];
    return pose_from_matrix(from_hmd(hmd.mDeviceToAbsoluteTracking), hmd.bPoseIsValid);
  }

  std::vector<ControllerSample> controllers() override {
    std::vector<ControllerSample> out;
    vr::TrackedDevicePose_t poses[vr::k_unMaxTrackedDeviceCount];
    vr::VRSystem()->GetDeviceToAbsoluteTrackingPose(vr::TrackingUniverseStanding, 0.f, poses,
                                                    vr::k_unMaxTrackedDeviceCount);
    for (uint32_t i = 0; i < vr::k_unMaxTrackedDeviceCount; ++i) {
      if (vr::VRSystem()->GetTrackedDeviceClass(i) != vr::TrackedDeviceClass_Controller) continue;
      ControllerSample c;
      const auto role = vr::VRSystem()->GetControllerRoleForTrackedDeviceIndex(i);
      if (role == vr::TrackedControllerRole_LeftHand)
        c.role = "left";
      else if (role == vr::TrackedControllerRole_RightHand)
        c.role = "right";
      else
        c.role = "unknown";
      c.pose = pose_from_matrix(from_hmd(poses[i].mDeviceToAbsoluteTracking), poses[i].bPoseIsValid);
      out.push_back(c);
    }
    return out;
  }

  ChaperoneBounds chaperone(bool* used_file_fallback) override {
    if (used_file_fallback) *used_file_fallback = false;
    float sx = 0.f, sz = 0.f;
    bool live_ok = false;
    if (vr::VRChaperone()) {
      live_ok = vr::VRChaperone()->GetPlayAreaSize(&sx, &sz);
    }
    ChaperoneBounds bounds = chaperone_from_play_area(sx > 0.f ? sx : 2.f, sz > 0.f ? sz : 2.f);

    if (vr::VRChaperoneSetup()) {
      uint32_t count = 0;
      vr::VRChaperoneSetup()->GetLiveCollisionBoundsInfo(nullptr, &count);
      if (count > 0) {
        std::vector<vr::HmdQuad_t> quads(count);
        if (vr::VRChaperoneSetup()->GetLiveCollisionBoundsInfo(quads.data(), &count)) {
          bool any = false;
          float min_x = 0, max_x = 0, min_z = 0, max_z = 0;
          for (uint32_t i = 0; i < count; ++i) {
            for (int k = 0; k < 4; ++k) {
              const float x = quads[i].vCorners[k].v[0];
              const float z = quads[i].vCorners[k].v[2];
              if (!any) {
                min_x = max_x = x;
                min_z = max_z = z;
                any = true;
              } else {
                min_x = std::min(min_x, x);
                max_x = std::max(max_x, x);
                min_z = std::min(min_z, z);
                max_z = std::max(max_z, z);
              }
            }
          }
          if (any) {
            bounds.min_x = min_x;
            bounds.max_x = max_x;
            bounds.min_z = min_z;
            bounds.max_z = max_z;
            bounds.valid = true;
          }
        }
      }
    }

    const bool stub = !live_ok || chaperone_looks_like_standby_stub(sx, sz);
    if (stub) {
      ChaperoneBounds file_bounds;
      std::string err;
      const std::string path = default_vrchap_path();
      if (!path.empty() && load_vrchap_file(path, &file_bounds, &err)) {
        if (used_file_fallback) *used_file_fallback = true;
        return file_bounds;
      }
    }
    return bounds;
  }

  std::vector<OverlaySample> overlays() override {
    std::vector<std::string> keys;
    const std::string vrcmd = find_vrcmd();
    if (!vrcmd.empty()) {
      std::string cmd = "LD_LIBRARY_PATH=/opt/steamvr/bin/linuxarm64:/opt/steamvr/bin/linux64 ";
      cmd += vrcmd;
      cmd += " --overlays 2>/dev/null";
      keys = parse_vrcmd_overlay_keys(run_capture(cmd));
    }
    const char* well_known[] = {
        "valve.steam.gamepadui.main",
        "valve.steam.gamepadui.bar",
    };
    for (const char* k : well_known) {
      keys.push_back(k);
    }
    {
      std::lock_guard<std::mutex> lock(mu_);
      for (const auto& kv : handles_) keys.push_back(kv.first);
    }

    std::vector<OverlaySample> out;
    std::map<std::string, bool> seen;
    for (const auto& key : keys) {
      if (seen[key]) continue;
      seen[key] = true;
      vr::VROverlayHandle_t handle = vr::k_ulOverlayHandleInvalid;
      if (vr::VROverlay()->FindOverlay(key.c_str(), &handle) != vr::VROverlayError_None) {
        continue;
      }
      OverlaySample sample;
      sample.key = key;
      char name[vr::k_unVROverlayMaxNameLength] = {0};
      vr::VROverlay()->GetOverlayName(handle, name, sizeof(name));
      sample.name = name;
      sample.visible = vr::VROverlay()->IsOverlayVisible(handle);
      vr::VROverlay()->GetOverlayWidthInMeters(handle, &sample.width_m);
      vr::VROverlayTransformType ttype = vr::VROverlayTransform_Invalid;
      vr::VROverlay()->GetOverlayTransformType(handle, &ttype);
      sample.transform_type = transform_type_name(ttype);
      // DashboardTab overlays return WrongTransformType from GetOverlayTransformAbsolute.
      // Always read the 3D pose from overlay coordinates at the center.
      vr::HmdVector2_t uv;
      uv.v[0] = 0.5f;
      uv.v[1] = 0.5f;
      vr::HmdMatrix34_t mat{};
      const auto pose_err = vr::VROverlay()->GetTransformForOverlayCoordinates(
          handle, vr::TrackingUniverseStanding, uv, &mat);
      sample.used_overlay_coordinates = true;
      sample.pose = pose_from_matrix(from_hmd(mat), pose_err == vr::VROverlayError_None);
      uint32_t flags = 0;
      vr::VROverlay()->GetOverlayFlags(handle, &flags);
      sample.flags = flags;
      uint32_t sort_order = 0;
      vr::VROverlay()->GetOverlaySortOrder(handle, &sort_order);
      sample.sort_order = sort_order;
      out.push_back(sample);
    }
    return out;
  }

  bool create_overlay(const std::string& key, const std::string& name, float width_m,
                      std::string* error) override {
    std::lock_guard<std::mutex> lock(mu_);
    vr::VROverlayHandle_t handle = vr::k_ulOverlayHandleInvalid;
    auto err = vr::VROverlay()->FindOverlay(key.c_str(), &handle);
    if (err != vr::VROverlayError_None) {
      err = vr::VROverlay()->CreateOverlay(key.c_str(), name.c_str(), &handle);
    }
    if (err != vr::VROverlayError_None) {
      if (error) *error = vr::VROverlay()->GetOverlayErrorNameFromEnum(err);
      return false;
    }
    vr::VROverlay()->SetOverlayWidthInMeters(handle, width_m);
    vr::VROverlay()->SetOverlayAlpha(handle, 1.0f);
    vr::VROverlay()->SetOverlayColor(handle, 1.0f, 1.0f, 1.0f);
    const bool cursor = key.find(".cursor") != std::string::npos;
    const OverlayPresentConfig cfg = mcp_overlay_present_config(cursor);
    auto set_flag = [&](uint32_t bit, bool enabled) {
      vr::VROverlay()->SetOverlayFlag(handle, static_cast<vr::VROverlayFlags>(bit), enabled);
    };
    set_flag(kOverlayFlagVisibleInDashboard, true);
    set_flag(kOverlayFlagHideLaserIntersection, true);
    set_flag(kOverlayFlagNoBackside, false);
    if (cursor) {
      set_flag(kOverlayFlagSortWithNonSceneOverlays, true);
      // Public OpenVR 2.18 VROverlayFlags is 32-bit, so bits 32/33 cannot be named in
      // the enum. When a Steam Frame runtime widens the flag type, apply the same
      // no_depth_test / no_depth_write bits that system.pointer uses (0x300200000).
      if constexpr (sizeof(vr::VROverlayFlags) >= 8) {
        vr::VROverlay()->SetOverlayFlag(
            handle, static_cast<vr::VROverlayFlags>(kSteamFrameOverlayNoDepthTest), true);
        vr::VROverlay()->SetOverlayFlag(
            handle, static_cast<vr::VROverlayFlags>(kSteamFrameOverlayNoDepthWrite), true);
      }
    }
    vr::VROverlay()->SetOverlaySortOrder(handle, cfg.sort_order);
    handles_[key] = handle;
    return true;
  }

  bool set_overlay_texture(const std::string& key, const OverlayTexture& tex,
                           std::string* error) override {
    std::lock_guard<std::mutex> lock(mu_);
    auto it = handles_.find(key);
    if (it == handles_.end()) {
      if (error) *error = "unknown overlay";
      return false;
    }
    auto err = vr::VROverlay()->SetOverlayRaw(it->second, const_cast<uint8_t*>(tex.rgba.data()),
                                              static_cast<uint32_t>(tex.width),
                                              static_cast<uint32_t>(tex.height), 4);
    if (err != vr::VROverlayError_None) {
      if (error) *error = vr::VROverlay()->GetOverlayErrorNameFromEnum(err);
      return false;
    }
    return true;
  }

  bool set_overlay_transform(const std::string& key, const Mat34& transform,
                             std::string* error) override {
    std::lock_guard<std::mutex> lock(mu_);
    auto it = handles_.find(key);
    if (it == handles_.end()) {
      if (error) *error = "unknown overlay";
      return false;
    }
    auto mat = to_hmd(transform);
    auto err = vr::VROverlay()->SetOverlayTransformAbsolute(it->second, vr::TrackingUniverseStanding,
                                                            &mat);
    if (err != vr::VROverlayError_None) {
      if (error) *error = vr::VROverlay()->GetOverlayErrorNameFromEnum(err);
      return false;
    }
    return true;
  }

  bool show_overlay(const std::string& key, bool visible, std::string* error) override {
    std::lock_guard<std::mutex> lock(mu_);
    auto it = handles_.find(key);
    if (it == handles_.end()) {
      if (error) *error = "unknown overlay";
      return false;
    }
    auto err = visible ? vr::VROverlay()->ShowOverlay(it->second)
                       : vr::VROverlay()->HideOverlay(it->second);
    if (err != vr::VROverlayError_None) {
      if (error) *error = vr::VROverlay()->GetOverlayErrorNameFromEnum(err);
      return false;
    }
    return true;
  }

  bool destroy_overlay(const std::string& key) override {
    std::lock_guard<std::mutex> lock(mu_);
    auto it = handles_.find(key);
    if (it == handles_.end()) return true;
    vr::VROverlay()->DestroyOverlay(it->second);
    handles_.erase(it);
    return true;
  }

 private:
  bool ready_ = false;
  std::mutex mu_;
  std::map<std::string, vr::VROverlayHandle_t> handles_;
};

}  // namespace

std::unique_ptr<VrBackend> make_openvr_backend() { return std::make_unique<OpenVrBackend>(); }

}  // namespace sf
