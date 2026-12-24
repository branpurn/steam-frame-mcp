#pragma once

#include "sf_json.hpp"
#include "sf_spatial.hpp"
#include "sf_vr.hpp"

#include <chrono>
#include <map>
#include <memory>
#include <mutex>
#include <string>

namespace sf {

class Scene {
 public:
  explicit Scene(VrBackend* backend);

  Json ping() const;
  Json spatial_state();
  Json cursor_state() const;
  Json cursor_glide(const Json& params);
  Json cursor_hide();
  Json draw_callout(const Json& params);
  Json draw_3d_object(const Json& params);
  Json clear_drawings(const Json& params);
  Json stage_point(const Json& params);

  void tick();

 private:
  struct Drawing {
    std::string id;
    std::string kind;  // callout or object
    std::string overlay_key;
    Vec3 position;
    float width_m = 0.45f;
  };

  Vec3 current_cursor_pos() const;
  bool ensure_cursor(std::string* error);
  void apply_cursor_pose();
  StagingInput make_staging_input();
  Vec3 resolve_target(const Json& params, bool* staged, StagingResult* staging);
  Json vec_json(Vec3 v) const;
  Json pose_json(const PoseSample& p) const;
  Json chaperone_json(const ChaperoneBounds& b, bool fallback) const;

  VrBackend* backend_;
  mutable std::mutex mu_;
  bool cursor_visible_ = false;
  Vec3 cursor_pos_{0.f, 1.4f, -1.f};
  Vec3 glide_from_{};
  Vec3 glide_to_{};
  bool gliding_ = false;
  std::chrono::steady_clock::time_point glide_start_{};
  float glide_duration_s_ = 0.45f;
  std::map<std::string, Drawing> drawings_;
  int next_id_ = 1;
};

}  // namespace sf
