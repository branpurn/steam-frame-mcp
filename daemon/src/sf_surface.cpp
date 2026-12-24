#include "sf_surface.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <sstream>

namespace sf {
namespace {

Json jnum(float v) { return Json(static_cast<double>(v)); }

}  // namespace

bool resting_candidate(const RestingSample& hand, Vec3 hmd_pos) {
  if (!hand.connected || !hand.valid) return false;
  if (hand.trigger_value >= kRestingTriggerMax) return false;
  if (hand.position.y < kRestingMinY || hand.position.y > kRestingMaxY) return false;
  const float dx = hand.position.x - hmd_pos.x;
  const float dz = hand.position.z - hmd_pos.z;
  const float xz = std::sqrt(dx * dx + dz * dz);
  return xz >= kRestingMinHmdXZ;
}

void resting_update(RestingHandState* state, const RestingSample& hand, Vec3 hmd_pos, float dt,
                    bool* should_register) {
  if (should_register) *should_register = false;
  if (!state || dt <= 0.f) return;
  if (!resting_candidate(hand, hmd_pos)) {
    state->still_s = 0.f;
    state->fired = false;
    state->has_pose = hand.valid && hand.connected;
    if (state->has_pose) {
      state->position = hand.position;
      state->orientation = hand.orientation;
    }
    return;
  }
  if (!state->has_pose) {
    state->has_pose = true;
    state->position = hand.position;
    state->orientation = hand.orientation;
    state->still_s = 0.f;
    state->fired = false;
    return;
  }
  const float lin = length(hand.position - state->position) / dt;
  const float ang = quat_angle_between(state->orientation, hand.orientation) / dt;
  state->position = hand.position;
  state->orientation = hand.orientation;
  if (lin < kRestingLinearSpeedMps && ang < kRestingAngularSpeedRad) {
    state->still_s += dt;
    if (state->still_s >= kRestingHoldS && !state->fired) {
      if (should_register) *should_register = true;
      state->fired = true;
    }
  } else {
    state->still_s = 0.f;
    state->fired = false;
  }
}

Vec3 surface_center_from_controller(Vec3 controller_pos, float y_offset_m) {
  return {controller_pos.x, controller_pos.y - y_offset_m, controller_pos.z};
}

float surface_yaw_from_sample(const RestingSample& hand) {
  return yaw_from_forward(hand.direction);
}

Vec3 surface_local_xz(const Surface& s, Vec3 world) {
  return rotate_yaw(world - s.center, -s.yaw_rad);
}

bool surface_contains_xz(const Surface& s, Vec3 p, float height_tol_m) {
  if (std::fabs(p.y - s.center.y) > height_tol_m) return false;
  const Vec3 local = surface_local_xz(s, p);
  return std::fabs(local.x) <= s.width_m * 0.5f + 1e-5f &&
         std::fabs(local.z) <= s.depth_m * 0.5f + 1e-5f;
}

void surface_corners(const Surface& s, Vec3 out[4]) {
  const float hx = s.width_m * 0.5f;
  const float hz = s.depth_m * 0.5f;
  const Vec3 local[4] = {{hx, 0.f, hz}, {hx, 0.f, -hz}, {-hx, 0.f, -hz}, {-hx, 0.f, hz}};
  for (int i = 0; i < 4; ++i) {
    Vec3 w = rotate_yaw(local[i], s.yaw_rad);
    w.y = 0.f;
    out[i] = s.center + w;
    out[i].y = s.center.y;
  }
}

int pick_corner_hit(const Surface& s, Vec3 ray_origin, Vec3 ray_dir, Vec3 controller_pos) {
  Vec3 corners[4];
  surface_corners(s, corners);
  int best = -1;
  float best_t = 1e9f;
  for (int i = 0; i < 4; ++i) {
    float t = 0.f;
    if (ray_hits_sphere(ray_origin, ray_dir, corners[i], kCornerHandleRadiusM, &t) && t < best_t) {
      best_t = t;
      best = i;
    }
  }
  if (best >= 0) return best;
  float best_d = kCornerProximityM;
  for (int i = 0; i < 4; ++i) {
    const float d = length(controller_pos - corners[i]);
    if (d <= best_d) {
      best_d = d;
      best = i;
    }
  }
  return best;
}

Surface resize_surface_corner(const Surface& s, int corner, Vec3 world_point) {
  Surface out = s;
  if (corner < 0 || corner > 3) return out;
  Vec3 corners[4];
  surface_corners(s, corners);
  const Vec3 fixed = corners[(corner + 2) % 4];
  Vec3 dragged = world_point;
  dragged.y = s.center.y;
  Vec3 center = (fixed + dragged) * 0.5f;
  center.y = s.center.y;
  out.center = center;
  const Vec3 local_drag = rotate_yaw(dragged - center, -s.yaw_rad);
  out.width_m = std::max(kMinSurfaceSizeM, std::fabs(local_drag.x) * 2.f);
  out.depth_m = std::max(kMinSurfaceSizeM, std::fabs(local_drag.z) * 2.f);
  return out;
}

Json surface_json(const Surface& s) {
  Json o = Json::object();
  o.set("id", Json(s.id));
  o.set("name", Json(s.name));
  o.set("x", jnum(s.center.x));
  o.set("y", jnum(s.center.y));
  o.set("z", jnum(s.center.z));
  o.set("width_m", jnum(s.width_m));
  o.set("depth_m", jnum(s.depth_m));
  o.set("yaw_rad", jnum(s.yaw_rad));
  o.set("source", Json(s.source));
  o.set("persistent", Json(!surface_is_passive(s)));
  return o;
}

bool parse_surface(const Json& j, Surface* out) {
  if (!out || !j.is_object()) return false;
  Surface s;
  s.id = j.at("id").as_string();
  s.name = j.at("name").as_string(s.id);
  s.center.x = static_cast<float>(j.at("x").as_number(0.0));
  s.center.y = static_cast<float>(j.at("y").as_number(0.8));
  s.center.z = static_cast<float>(j.at("z").as_number(0.0));
  if (j.at("center").is_object()) {
    const Json& c = j.at("center");
    s.center.x = static_cast<float>(c.at("x").as_number(s.center.x));
    s.center.y = static_cast<float>(c.at("y").as_number(s.center.y));
    s.center.z = static_cast<float>(c.at("z").as_number(s.center.z));
  }
  s.width_m = static_cast<float>(j.at("width_m").as_number(kDefaultSurfaceWidthM));
  s.depth_m = static_cast<float>(j.at("depth_m").as_number(kDefaultSurfaceDepthM));
  s.yaw_rad = static_cast<float>(j.at("yaw_rad").as_number(0.0));
  s.source = j.at("source").as_string("manual");
  s.persistent = j.at("persistent").as_bool(true);
  if (s.width_m < kMinSurfaceSizeM) s.width_m = kMinSurfaceSizeM;
  if (s.depth_m < kMinSurfaceSizeM) s.depth_m = kMinSurfaceSizeM;
  *out = s;
  return true;
}

std::string default_config_dir() {
  if (const char* env = std::getenv("STEAM_FRAME_MCP_CONFIG_DIR")) {
    if (env[0] != '\0') return env;
  }
  if (const char* xdg = std::getenv("XDG_CONFIG_HOME")) {
    if (xdg[0] != '\0') return std::string(xdg) + "/steam-frame-mcp";
  }
  if (const char* home = std::getenv("HOME")) {
    if (home[0] != '\0') return std::string(home) + "/.config/steam-frame-mcp";
  }
  return "/tmp/steam-frame-mcp";
}

std::string surfaces_json_path() { return default_config_dir() + "/surfaces.json"; }

std::string SurfaceRegistry::next_id() { return "surface-" + std::to_string(next_id_++); }

Surface* SurfaceRegistry::find(const std::string& id) {
  for (auto& s : surfaces_) {
    if (s.id == id) return &s;
  }
  return nullptr;
}

const Surface* SurfaceRegistry::find(const std::string& id) const {
  for (const auto& s : surfaces_) {
    if (s.id == id) return &s;
  }
  return nullptr;
}

bool SurfaceRegistry::contains_controller(Vec3 p) const {
  for (const auto& s : surfaces_) {
    if (surface_contains_xz(s, p, kSurfaceHeightTolM)) return true;
  }
  return false;
}

Surface SurfaceRegistry::add(Surface s) {
  if (s.id.empty() || find(s.id)) s.id = next_id();
  // Keep next_id_ ahead of any numeric suffix already present.
  if (s.id.rfind("surface-", 0) == 0) {
    const int n = std::atoi(s.id.c_str() + 8);
    if (n >= next_id_) next_id_ = n + 1;
  }
  surfaces_.push_back(s);
  return surfaces_.back();
}

bool SurfaceRegistry::remove(const std::string& id) {
  auto it = std::find_if(surfaces_.begin(), surfaces_.end(),
                         [&](const Surface& s) { return s.id == id; });
  if (it == surfaces_.end()) return false;
  surfaces_.erase(it);
  return true;
}

Json SurfaceRegistry::to_json() const {
  Json arr = Json::array();
  for (const auto& s : surfaces_) arr.push(surface_json(s));
  return arr;
}

int SurfaceRegistry::passive_count() const {
  int n = 0;
  for (const auto& s : surfaces_) {
    if (surface_is_passive(s)) ++n;
  }
  return n;
}

std::vector<std::string> SurfaceRegistry::cap_passive(int max_passive) {
  std::vector<std::string> evicted;
  while (passive_count() > max_passive) {
    auto it = std::find_if(surfaces_.begin(), surfaces_.end(),
                           [](const Surface& s) { return surface_is_passive(s); });
    if (it == surfaces_.end()) break;
    evicted.push_back(it->id);
    surfaces_.erase(it);
  }
  return evicted;
}

std::vector<std::string> SurfaceRegistry::clear_passive() {
  std::vector<std::string> removed;
  for (const auto& s : surfaces_) {
    if (surface_is_passive(s)) removed.push_back(s.id);
  }
  surfaces_.erase(std::remove_if(surfaces_.begin(), surfaces_.end(),
                                 [](const Surface& s) { return surface_is_passive(s); }),
                  surfaces_.end());
  return removed;
}

bool SurfaceRegistry::load(const std::string& path, std::string* error) {
  std::ifstream in(path);
  if (!in) {
    if (error) *error = "missing";
    return false;
  }
  std::ostringstream ss;
  ss << in.rdbuf();
  std::string err;
  Json root = Json::parse(ss.str(), &err);
  if (!err.empty()) {
    if (error) *error = err;
    return false;
  }
  const Json& arr = root.is_array() ? root : root.at("surfaces");
  if (!arr.is_array()) {
    if (error) *error = "surfaces array missing";
    return false;
  }
  surfaces_.clear();
  next_id_ = 1;
  for (const auto& item : arr.items()) {
    Surface s;
    if (!parse_surface(item, &s)) continue;
    // Passive resting surfaces are session-only; ignore any left on disk by older builds.
    if (surface_is_passive(s)) continue;
    add(s);
  }
  return true;
}

bool SurfaceRegistry::save(const std::string& path, std::string* error) const {
  std::filesystem::path p(path);
  std::error_code ec;
  if (!p.parent_path().empty()) std::filesystem::create_directories(p.parent_path(), ec);
  Json root = Json::object();
  Json persisted = Json::array();
  for (const auto& s : surfaces_) {
    if (surface_is_passive(s)) continue;  // session-only
    persisted.push(surface_json(s));
  }
  root.set("surfaces", std::move(persisted));
  const std::string tmp = path + ".tmp";
  {
    std::ofstream out(tmp);
    if (!out) {
      if (error) *error = "write failed";
      return false;
    }
    out << root.dump() << "\n";
  }
  std::filesystem::rename(tmp, path, ec);
  if (ec) {
    if (error) *error = ec.message();
    return false;
  }
  return true;
}

bool SurfaceRegistry::load_default() {
  std::string err;
  return load(surfaces_json_path(), &err);
}

bool SurfaceRegistry::save_default() const {
  std::string err;
  return save(surfaces_json_path(), &err);
}

RestingSample sample_from_controller(const ControllerSample& c) {
  RestingSample s;
  s.role = c.role;
  s.connected = c.connected;
  s.valid = c.pose.valid;
  s.position = c.pose.valid ? c.pose.position : c.origin;
  s.orientation = c.pose.orientation;
  s.direction = c.direction;
  s.trigger_value = c.trigger_value;
  return s;
}

}  // namespace sf
