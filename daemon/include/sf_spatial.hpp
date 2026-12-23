#pragma once

#include "sf_math.hpp"

#include <string>
#include <vector>

namespace sf {

constexpr float kNeighborSpacingM = 0.45f;
constexpr float kMaxKeepoutRadiusM = 0.40f;

struct PanelPose {
  std::string key;
  Vec3 position;
  float width_m = 1.f;
};

struct ChaperoneBounds {
  float min_x = -1.f;
  float max_x = 1.f;
  float min_z = -1.f;
  float max_z = 1.f;
  float floor_y = 0.f;
  float play_width = 2.f;
  float play_depth = 2.f;
  bool valid = false;
};

struct StagingInput {
  Vec3 hmd_position;
  Mat34 hmd_pose;
  std::vector<PanelPose> panels;
  ChaperoneBounds chaperone;
  float preferred_distance_m = 1.0f;
  float height_offset_m = -0.12f;
  float clearance_m = 0.22f;
  float inset_m = 0.25f;
};

struct StagingResult {
  Vec3 point;
  bool avoided_panels = false;
  bool clamped = false;
  std::string reason;
};

ChaperoneBounds chaperone_from_play_area(float width, float depth);
float panel_keepout_radius(const PanelPose& panel, float clearance_m);
bool point_overlaps_panel(Vec3 point, const PanelPose& panel, float clearance_m);
Vec3 clamp_to_chaperone(Vec3 point, const ChaperoneBounds& bounds, float inset_m, bool* clamped);
StagingResult compute_staging_point(const StagingInput& in);

}  // namespace sf
