#include "sf_vr.hpp"

#include <map>
#include <mutex>

namespace sf {
namespace {

PoseSample make_pose(Vec3 p) {
  PoseSample s;
  s.valid = true;
  s.position = p;
  s.matrix = identity_at(p);
  s.orientation = mat_to_quat(s.matrix);
  return s;
}

class MockBackend : public VrBackend {
 public:
  bool init(std::string* error) override {
    (void)error;
    ready_ = true;
    return true;
  }
  void shutdown() override { ready_ = false; }
  bool ready() const override { return ready_; }
  const char* name() const override { return "mock"; }

  PoseSample hmd_pose() override { return make_pose({0.f, 1.6f, 0.f}); }

  std::vector<ControllerSample> controllers() override {
    return {
        {"left", make_pose({-0.25f, 1.1f, -0.35f})},
        {"right", make_pose({0.25f, 1.1f, -0.35f})},
    };
  }

  ChaperoneBounds chaperone(bool* used_file_fallback) override {
    if (used_file_fallback) *used_file_fallback = false;
    return chaperone_from_play_area(2.0f, 2.0f);
  }

  std::vector<OverlaySample> overlays() override {
    std::lock_guard<std::mutex> lock(mu_);
    std::vector<OverlaySample> out;
    auto add_system = [&](const char* key, const char* type, Vec3 pos, float width) {
      OverlaySample o;
      o.key = key;
      o.name = key;
      o.visible = true;
      o.width_m = width;
      o.transform_type = type;
      o.pose = make_pose(pos);
      o.used_overlay_coordinates = true;
      o.flags = 0;
      out.push_back(o);
    };
    add_system("valve.steam.gamepadui.main", "DashboardTab", {0.f, 1.4f, -1.2f}, 1.4f);
    add_system("valve.steam.gamepadui.bar", "Absolute", {0.f, 0.9f, -1.1f}, 1.1f);
    add_system("gamescope.gamescope-0.window.1001", "DashboardTab", {0.7f, 1.35f, -1.0f}, 0.9f);
    for (const auto& kv : overlays_) {
      OverlaySample o;
      o.key = kv.first;
      o.name = kv.second.name;
      o.visible = kv.second.visible;
      o.width_m = kv.second.width_m;
      o.transform_type = "Absolute";
      o.pose = make_pose(mat_translation(kv.second.transform));
      o.pose.matrix = kv.second.transform;
      o.pose.orientation = mat_to_quat(kv.second.transform);
      o.used_overlay_coordinates = true;
      o.flags = kv.second.flags;
      o.sort_order = kv.second.sort_order;
      o.steam_frame_flags = kv.second.steam_frame_flags;
      out.push_back(o);
    }
    return out;
  }

  bool create_overlay(const std::string& key, const std::string& name, float width_m,
                      std::string* error) override {
    (void)error;
    std::lock_guard<std::mutex> lock(mu_);
    Overlay o;
    o.name = name;
    o.width_m = width_m;
    o.visible = false;
    o.transform = identity_at({0.f, 1.4f, -1.f});
    const bool cursor = key.find(".cursor") != std::string::npos;
    const OverlayPresentConfig cfg = mcp_overlay_present_config(cursor);
    o.flags = cfg.flags;
    o.sort_order = cfg.sort_order;
    o.steam_frame_flags = cfg.steam_frame_flags;
    overlays_[key] = o;
    return true;
  }

  bool set_overlay_texture(const std::string& key, const OverlayTexture& tex,
                           std::string* error) override {
    std::lock_guard<std::mutex> lock(mu_);
    auto it = overlays_.find(key);
    if (it == overlays_.end()) {
      if (error) *error = "unknown overlay";
      return false;
    }
    it->second.texture = tex;
    return true;
  }

  bool set_overlay_transform(const std::string& key, const Mat34& transform,
                             std::string* error) override {
    std::lock_guard<std::mutex> lock(mu_);
    auto it = overlays_.find(key);
    if (it == overlays_.end()) {
      if (error) *error = "unknown overlay";
      return false;
    }
    it->second.transform = transform;
    return true;
  }

  bool show_overlay(const std::string& key, bool visible, std::string* error) override {
    std::lock_guard<std::mutex> lock(mu_);
    auto it = overlays_.find(key);
    if (it == overlays_.end()) {
      if (error) *error = "unknown overlay";
      return false;
    }
    it->second.visible = visible;
    return true;
  }

  bool destroy_overlay(const std::string& key) override {
    std::lock_guard<std::mutex> lock(mu_);
    overlays_.erase(key);
    return true;
  }

 private:
  struct Overlay {
    std::string name;
    float width_m = 0.2f;
    bool visible = false;
    Mat34 transform;
    OverlayTexture texture;
    uint32_t flags = 0;
    uint32_t sort_order = 0;
    uint64_t steam_frame_flags = 0;
  };

  bool ready_ = false;
  std::mutex mu_;
  std::map<std::string, Overlay> overlays_;
};

}  // namespace

std::unique_ptr<VrBackend> make_mock_backend() { return std::make_unique<MockBackend>(); }

}  // namespace sf
