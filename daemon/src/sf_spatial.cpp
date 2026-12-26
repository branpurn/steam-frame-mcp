#include "sf_spatial.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace sf {

ChaperoneBounds chaperone_from_play_area(float width, float depth) {
  ChaperoneBounds b;
  b.play_width = width;
  b.play_depth = depth;
  b.min_x = -width * 0.5f;
  b.max_x = width * 0.5f;
  b.min_z = -depth * 0.5f;
  b.max_z = depth * 0.5f;
  b.floor_y = 0.f;
  b.valid = width > 0.05f && depth > 0.05f;
  b.play_rect[0] = {b.max_x, 0.f, b.max_z};
  b.play_rect[1] = {b.min_x, 0.f, b.max_z};
  b.play_rect[2] = {b.min_x, 0.f, b.min_z};
  b.play_rect[3] = {b.max_x, 0.f, b.min_z};
  b.has_play_rect = b.valid;
  return b;
}

float panel_keepout_radius(const PanelPose& panel, float clearance_m) {
  const float half = std::max(0.15f, panel.width_m * 0.5f);
  return std::min(half + clearance_m, kMaxKeepoutRadiusM);
}

bool point_overlaps_panel(Vec3 point, const PanelPose& panel, float clearance_m) {
  const Vec3 d = point - panel.position;
  return length(d) < panel_keepout_radius(panel, clearance_m);
}

Vec3 clamp_to_chaperone(Vec3 point, const ChaperoneBounds& bounds, float inset_m, bool* clamped) {
  if (clamped) *clamped = false;
  if (!bounds.valid) {
    return point;
  }
  const float min_x = bounds.min_x + inset_m;
  const float max_x = bounds.max_x - inset_m;
  const float min_z = bounds.min_z + inset_m;
  const float max_z = bounds.max_z - inset_m;
  Vec3 out = point;
  if (min_x <= max_x) {
    const float nx = clampf(out.x, min_x, max_x);
    if (nx != out.x && clamped) *clamped = true;
    out.x = nx;
  }
  if (min_z <= max_z) {
    const float nz = clampf(out.z, min_z, max_z);
    if (nz != out.z && clamped) *clamped = true;
    out.z = nz;
  }
  const float min_y = bounds.floor_y + 0.35f;
  const float max_y = bounds.floor_y + 2.2f;
  const float ny = clampf(out.y, min_y, max_y);
  if (ny != out.y && clamped) *clamped = true;
  out.y = ny;
  return out;
}

namespace {

float min_panel_gap(Vec3 point, const std::vector<PanelPose>& panels, float clearance_m) {
  float best = std::numeric_limits<float>::max();
  if (panels.empty()) return best;
  for (const auto& panel : panels) {
    const float gap = length(point - panel.position) - panel_keepout_radius(panel, clearance_m);
    best = std::min(best, gap);
  }
  return best;
}

}  // namespace

StagingResult compute_staging_point(const StagingInput& in) {
  StagingResult result;
  const Vec3 forward = hmd_forward(in.hmd_pose);
  const Vec3 right = hmd_right(in.hmd_pose);
  const Vec3 up = {0.f, 1.f, 0.f};
  const float step = kNeighborSpacingM;

  const float distances[] = {in.preferred_distance_m, 0.85f, 1.15f, 0.7f};
  const float laterals[] = {0.f, -step, step, -2.f * step, 2.f * step, -3.f * step, 3.f * step};
  const float verticals[] = {in.height_offset_m, in.height_offset_m + 0.18f,
                             in.height_offset_m - 0.16f};

  Vec3 fallback = in.hmd_position + forward * in.preferred_distance_m + up * in.height_offset_m;
  bool fallback_clamped = false;
  fallback = clamp_to_chaperone(fallback, in.chaperone, in.inset_m, &fallback_clamped);
  float best_gap = min_panel_gap(fallback, in.panels, in.clearance_m);
  Vec3 best_fallback = fallback;
  bool best_fallback_clamped = fallback_clamped;

  for (float dist : distances) {
    for (float lat : laterals) {
      for (float vert : verticals) {
        Vec3 candidate =
            in.hmd_position + forward * dist + right * lat + up * vert;
        bool clamped = false;
        candidate = clamp_to_chaperone(candidate, in.chaperone, in.inset_m, &clamped);
        const float gap = min_panel_gap(candidate, in.panels, in.clearance_m);
        if (gap > best_gap) {
          best_gap = gap;
          best_fallback = candidate;
          best_fallback_clamped = clamped;
        }
        bool overlap = false;
        for (const auto& panel : in.panels) {
          if (point_overlaps_panel(candidate, panel, in.clearance_m)) {
            overlap = true;
            break;
          }
        }
        if (!overlap) {
          result.point = candidate;
          result.avoided_panels = true;
          result.clamped = clamped;
          result.reason = "clear HMD-relative staging point";
          return result;
        }
      }
    }
  }

  result.point = best_fallback;
  result.avoided_panels = best_gap >= 0.f;
  result.clamped = best_fallback_clamped;
  result.reason = "fallback in front of HMD after panel search";
  return result;
}

bool is_cursor_overlay_key(const std::string& key) {
  if (key == "steam.frame.mcp.cursor") return true;
  constexpr const char* suffix = ".cursor";
  const size_t n = key.size();
  const size_t m = 7;
  return n >= m && key.compare(n - m, m, suffix) == 0;
}

bool is_cursor_family_overlay_key(const std::string& key) {
  return is_cursor_overlay_key(key) || key == "steam.frame.mcp.cursor_bubbles";
}

bool is_helper_overlay_key(const std::string& key) {
  return is_cursor_family_overlay_key(key) || key == "steam.frame.mcp.scenegraph" ||
         key == "steam.frame.mcp.toast";
}

float overlay_height_m(float width_m, float height_m) {
  if (height_m > 1e-4f) return height_m;
  return width_m * (kDefaultOverlayAspectH / kDefaultOverlayAspectW);
}

bool ray_hits_overlay_quad(Vec3 origin, Vec3 direction, const OverlayQuad& overlay, OverlayHit* out) {
  if (!overlay.visible) return false;
  const Vec3 dir = normalize(direction);
  const Vec3 center = mat_translation(overlay.pose);
  const Vec3 normal = overlay_front_normal(overlay.pose);
  const float denom = dot(dir, normal);
  if (std::fabs(denom) < 1e-6f) return false;
  const float t = dot(center - origin, normal) / denom;
  if (t < 1e-4f || t > 50.f) return false;
  const Vec3 point = origin + dir * t;
  const Vec3 x_axis = normalize(mat_axis_x(overlay.pose));
  const Vec3 y_axis = normalize(mat_axis_y(overlay.pose));
  const Vec3 local = point - center;
  const float local_x = dot(local, x_axis);
  const float local_y = dot(local, y_axis);
  const float width = std::max(1e-4f, overlay.width_m);
  const float height = overlay_height_m(width, overlay.height_m);
  if (std::fabs(local_x) > width * 0.5f + 1e-5f) return false;
  if (std::fabs(local_y) > height * 0.5f + 1e-5f) return false;
  if (out) {
    out->hit = true;
    out->overlay_key = overlay.key;
    out->overlay_name = overlay.name;
    out->point = point;
    out->normal = normal;
    // Overlay UV: (0,0) lower-left, (1,1) upper-right — matches
    // GetTransformForOverlayCoordinates / ComputeOverlayIntersection.
    out->uv = {0.5f + local_x / width, 0.5f + local_y / height};
    out->distance_m = t;
  }
  return true;
}

bool ray_hits_overlay(Vec3 origin, Vec3 direction, const OverlayQuad& overlay, OverlayHit* out) {
  if (is_helper_overlay_key(overlay.key)) return false;
  return ray_hits_overlay_quad(origin, direction, overlay, out);
}

bool ray_hits_cursor_family(Vec3 origin, Vec3 direction, Vec3 cursor_pos, float cursor_width_m,
                            const OverlayQuad* cursor_quad, const OverlayQuad* bubble_quad,
                            float* t_hit) {
  float best = 1e9f;
  bool hit = false;
  float t = 0.f;
  if (ray_hits_cursor_overlay(origin, direction, cursor_pos, cursor_width_m, &t) && t < best) {
    hit = true;
    best = t;
  }
  OverlayHit quad;
  if (cursor_quad && ray_hits_overlay_quad(origin, direction, *cursor_quad, &quad) &&
      quad.distance_m < best) {
    hit = true;
    best = quad.distance_m;
  }
  if (bubble_quad && ray_hits_overlay_quad(origin, direction, *bubble_quad, &quad) &&
      quad.distance_m < best) {
    hit = true;
    best = quad.distance_m;
  }
  if (hit && t_hit) *t_hit = best;
  return hit;
}

OverlayHit closest_overlay_hit(Vec3 origin, Vec3 direction,
                               const std::vector<OverlayQuad>& overlays) {
  OverlayHit best;
  for (const auto& overlay : overlays) {
    OverlayHit candidate;
    if (!ray_hits_overlay(origin, direction, overlay, &candidate)) continue;
    if (!best.hit || candidate.distance_m < best.distance_m) {
      best = std::move(candidate);
    }
  }
  return best;
}

Vec3 open_air_aim_point(Vec3 origin, Vec3 direction, float distance_m) {
  return origin + normalize(direction) * distance_m;
}

Mat34 compose_world_tip_pose(const Mat34& controller_world_pose,
                             const Mat34& tracking_to_component_local) {
  return mat_mul(controller_world_pose, tracking_to_component_local);
}

LaserRay laser_ray_from_world_pose(const Mat34& world_pose, bool tip_calibrated) {
  LaserRay ray;
  ray.origin = mat_translation(world_pose);
  ray.direction = controller_forward(world_pose);
  ray.tip_calibrated = tip_calibrated;
  return ray;
}

LaserRay controller_laser_from_tip(const Mat34& controller_world_pose,
                                   const Mat34& tracking_to_component_local) {
  return laser_ray_from_world_pose(
      compose_world_tip_pose(controller_world_pose, tracking_to_component_local), true);
}

float cursor_idle_alpha(float idle_s, float idle_timeout_s, float fade_duration_s) {
  if (idle_s < idle_timeout_s) return 1.f;
  if (fade_duration_s <= 1e-4f) return 0.f;
  return clampf(1.f - (idle_s - idle_timeout_s) / fade_duration_s, 0.f, 1.f);
}

bool ray_hits_cursor_overlay(Vec3 origin, Vec3 direction, Vec3 cursor_pos, float width_m,
                             float* t_hit) {
  return ray_hits_sphere(origin, normalize(direction), cursor_pos,
                         cursor_overlay_hit_radius(width_m), t_hit);
}

bool ray_hits_model_bounds(Vec3 origin, Vec3 direction, const ModelRayBounds& model, float* t_hit) {
  Vec3 half = model.half_extents;
  half.x = std::max(half.x, 0.001f);
  half.y = std::max(half.y, 0.001f);
  half.z = std::max(half.z, 0.001f);
  const Vec3 center = model_collider_center(model.position, half, model.bottom_offset_y);
  return ray_hits_obb(origin, direction, center, half, model.rotation, t_hit);
}

}  // namespace sf
