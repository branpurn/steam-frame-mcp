#include "sf_physics.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <limits>
#include <string>

namespace sf {
namespace {

void apply_support_friction(PhysicsBody* b, float dt) {
  const float damp = clampf(1.f - b->friction * 8.f * dt, 0.f, 1.f);
  b->velocity.x *= damp;
  b->velocity.z *= damp;
}

bool on_floor(const PhysicsBody& b, float bottom_off, float floor_y) {
  return (b.position.y - bottom_off) <= floor_y + 0.002f;
}

bool on_surface_top(const PhysicsBody& b, float bottom_off, const Surface& s) {
  const float top = s.center.y;
  const float bottom = b.position.y - bottom_off;
  if (std::fabs(bottom - top) > 0.02f) return false;
  Vec3 probe = b.position;
  probe.y = top;
  return surface_contains_xz(s, probe, 0.05f);
}

void collide_floor(PhysicsBody* b, float bottom_off, float floor_y, float dt) {
  const float bottom = b->position.y - bottom_off;
  if (bottom >= floor_y) return;
  b->position.y = floor_y + bottom_off;
  if (b->velocity.y < 0.f) {
    b->velocity.y = -b->velocity.y * b->restitution;
    if (std::fabs(b->velocity.y) < 0.12f) b->velocity.y = 0.f;
  }
  apply_support_friction(b, dt);
}

void collide_surface(PhysicsBody* b, Vec3 half, float bottom_off, const Surface& s, float dt) {
  Vec3 probe = b->position;
  probe.y = s.center.y;
  const Vec3 local = surface_local_xz(s, probe);
  const float hx = s.width_m * 0.5f + half.x * 0.25f;
  const float hz = s.depth_m * 0.5f + half.z * 0.25f;
  if (std::fabs(local.x) > hx || std::fabs(local.z) > hz) return;
  const float top = s.center.y;
  const float bottom = b->position.y - bottom_off;
  const float body_top = bottom + 2.f * half.y;
  if (bottom > top + 0.02f) return;
  if (body_top < top) return;
  if (b->velocity.y > 0.25f && bottom > top) return;
  b->position.y = top + bottom_off;
  if (b->velocity.y < 0.f) {
    b->velocity.y = -b->velocity.y * b->restitution;
    if (std::fabs(b->velocity.y) < 0.12f) b->velocity.y = 0.f;
  }
  apply_support_friction(b, dt);
}

void collide_aabb_walls(PhysicsBody* b, Vec3 half, const ChaperoneBounds& bounds) {
  if (!bounds.valid) return;
  const float rest = kPhysicsSoftWallRestitution;
  if (b->position.x + half.x > bounds.max_x) {
    b->position.x = bounds.max_x - half.x;
    if (b->velocity.x > 0.f) b->velocity.x = -b->velocity.x * rest;
  }
  if (b->position.x - half.x < bounds.min_x) {
    b->position.x = bounds.min_x + half.x;
    if (b->velocity.x < 0.f) b->velocity.x = -b->velocity.x * rest;
  }
  if (b->position.z + half.z > bounds.max_z) {
    b->position.z = bounds.max_z - half.z;
    if (b->velocity.z > 0.f) b->velocity.z = -b->velocity.z * rest;
  }
  if (b->position.z - half.z < bounds.min_z) {
    b->position.z = bounds.min_z + half.z;
    if (b->velocity.z < 0.f) b->velocity.z = -b->velocity.z * rest;
  }
}

void collide_play_rect(PhysicsBody* b, Vec3 half, const ChaperoneBounds& bounds) {
  if (!bounds.has_play_rect) {
    collide_aabb_walls(b, half, bounds);
    return;
  }
  if (point_in_play_area(b->position, bounds)) return;
  collide_aabb_walls(b, half, bounds);
}

bool role_claimed(const std::vector<std::string>* claimed, const std::string& role) {
  if (!claimed || role.empty()) return false;
  return std::find(claimed->begin(), claimed->end(), role) != claimed->end();
}

const ControllerKinematic* find_hand(const std::vector<ControllerKinematic>& controllers,
                                     const std::string& role) {
  for (const auto& c : controllers) {
    if (c.role == role) return &c;
  }
  return nullptr;
}

void attach_grab(PhysicsBody* body, const ControllerKinematic& c) {
  body->grabbed_by = c.role;
  body->sleeping = false;
  const Quat q = quat_normalize(c.orientation);
  const Quat inv = quat_conj(q);
  body->grab_local_pos = quat_rotate(inv, body->position - c.position);
  body->grab_local_rot = quat_mul(inv, quat_normalize(body->rotation));
  body->grab_vel_smooth = c.velocity;
  body->velocity = c.velocity;
}

void track_grab(PhysicsBody* body, const ControllerKinematic& c, float dt) {
  const Quat q = quat_normalize(c.orientation);
  body->position = c.position + quat_rotate(q, body->grab_local_pos);
  body->rotation = quat_normalize(quat_mul(q, body->grab_local_rot));
  const float tau = std::max(kGrabVelTauS, 1e-4f);
  const float a = 1.f - std::exp(-std::max(dt, 0.f) / tau);
  body->grab_vel_smooth = body->grab_vel_smooth + (c.velocity - body->grab_vel_smooth) * a;
  body->velocity = body->grab_vel_smooth;
  body->sleeping = false;
}

bool try_grab(PhysicsBody* body, Vec3 aabb_center, Vec3 half,
              const std::vector<ControllerKinematic>& controllers,
              std::vector<std::string>* claimed_hands) {
  const ControllerKinematic* best = nullptr;
  float best_d = kGrabReachM + 1.f;
  for (const auto& c : controllers) {
    if (!controller_wants_grab(c)) continue;
    if (role_claimed(claimed_hands, c.role)) continue;
    const float d = aabb_surface_distance(aabb_center, half, c.position);
    if (d <= kGrabReachM && d < best_d) {
      best = &c;
      best_d = d;
    }
  }
  if (!best) return false;
  attach_grab(body, *best);
  if (claimed_hands) claimed_hands->push_back(best->role);
  return true;
}

}  // namespace

bool update_grip_gesture(GripGestureState* state, float grip_value, bool grip_pressed) {
  if (!state) return false;
  if (grip_value > 0.f) state->saw_analog = true;
  if (!state->held) {
    if (grip_value >= kGripGestureEngage) {
      state->held = true;
      state->used_binary_fallback = false;
    } else if (!state->saw_analog && grip_pressed && grip_value <= 0.f) {
      state->held = true;
      state->used_binary_fallback = true;
    }
    return state->held;
  }
  if (state->used_binary_fallback) {
    if (!grip_pressed) {
      state->held = false;
      state->used_binary_fallback = false;
    }
    return state->held;
  }
  if (grip_value <= kGripGestureRelease) {
    state->held = false;
  }
  return state->held;
}

bool controller_wants_grab(const ControllerKinematic& c) {
  if (!c.connected || c.outline_dragging || c.ray_dragging) return false;
  if (c.trigger_value >= kGrabTrigger) return true;
  if (c.grip_held) return true;
  if (c.grip_value >= kGripGestureEngage) return true;
  return c.grip && c.grip_value <= 0.f;
}

float aabb_surface_distance(Vec3 center, Vec3 half, Vec3 point) {
  const Vec3 d = point - center;
  const Vec3 q{clampf(d.x, -half.x, half.x), clampf(d.y, -half.y, half.y),
               clampf(d.z, -half.z, half.z)};
  return length(d - q);
}

bool point_in_play_area(Vec3 p, const ChaperoneBounds& bounds) {
  if (bounds.has_play_rect) {
    float sign = 0.f;
    for (int i = 0; i < 4; ++i) {
      const Vec3 a = bounds.play_rect[i];
      const Vec3 b = bounds.play_rect[(i + 1) % 4];
      const float cross = (b.x - a.x) * (p.z - a.z) - (b.z - a.z) * (p.x - a.x);
      if (i == 0) {
        sign = cross;
      } else if (sign * cross < -1e-8f) {
        return false;
      }
    }
    return true;
  }
  if (!bounds.valid) return true;
  return p.x >= bounds.min_x && p.x <= bounds.max_x && p.z >= bounds.min_z && p.z <= bounds.max_z;
}

void apply_impulse(PhysicsBody* body, Vec3 impulse) {
  if (!body || !body->enabled) return;
  const float mass = std::max(body->mass, 1e-4f);
  body->velocity = body->velocity + impulse * (1.f / mass);
  body->sleeping = false;
}

void physics_step(PhysicsBody* body, float dt, const PhysicsWorld& world,
                  const std::vector<ControllerKinematic>& controllers,
                  std::vector<std::string>* claimed_hands) {
  if (!body || !body->enabled || dt <= 0.f) return;
  Vec3 half = body->half_extents;
  half.x = std::max(half.x, 0.001f);
  half.y = std::max(half.y, 0.001f);
  half.z = std::max(half.z, 0.001f);
  const float bottom_off = body->has_bottom_offset ? body->bottom_offset_y : half.y;
  const Vec3 aabb_center{body->position.x, body->position.y - bottom_off + half.y, body->position.z};

  if (!body->grabbed_by.empty()) {
    const ControllerKinematic* hand = find_hand(controllers, body->grabbed_by);
    if (hand && controller_wants_grab(*hand)) {
      track_grab(body, *hand, dt);
      return;
    }
    body->velocity = body->grab_vel_smooth;
    body->sleeping = false;
    if (claimed_hands) {
      claimed_hands->erase(std::remove(claimed_hands->begin(), claimed_hands->end(), body->grabbed_by),
                           claimed_hands->end());
    }
    body->grabbed_by.clear();
  } else if (try_grab(body, aabb_center, half, controllers, claimed_hands)) {
    const ControllerKinematic* hand = find_hand(controllers, body->grabbed_by);
    if (hand) track_grab(body, *hand, dt);
    return;
  }

  for (const auto& c : controllers) {
    if (!c.connected) continue;
    if (controller_wants_grab(c)) continue;
    const float speed = length(c.velocity);
    if (speed <= kControllerPokeSpeed) continue;
    const Vec3 d = c.position - aabb_center;
    const Vec3 lim = half + Vec3{kControllerPokeRadius, kControllerPokeRadius, kControllerPokeRadius};
    if (std::fabs(d.x) > lim.x || std::fabs(d.y) > lim.y || std::fabs(d.z) > lim.z) continue;
    body->sleeping = false;
    const Vec3 rel = c.velocity - body->velocity;
    body->velocity = body->velocity + rel * 0.85f;
  }

  if (body->sleeping) return;

  body->velocity.y += world.gravity * dt;
  body->position = body->position + body->velocity * dt;

  collide_floor(body, bottom_off, world.floor_y, dt);
  for (const auto& s : world.surfaces) collide_surface(body, half, bottom_off, s, dt);
  collide_play_rect(body, half, world.chaperone);

  bool supported = on_floor(*body, bottom_off, world.floor_y);
  if (!supported) {
    for (const auto& s : world.surfaces) {
      if (on_surface_top(*body, bottom_off, s)) {
        supported = true;
        break;
      }
    }
  }
  if (supported && length(body->velocity) < kPhysicsSleepSpeed) {
    body->velocity = {0.f, 0.f, 0.f};
    body->sleeping = true;
  }
}

std::string resolve_obj_path(const std::string& source, const std::string& stock_dir) {
  if (source.empty()) return {};
  if (source.size() >= 4) {
    std::string ext = source.substr(source.size() - 4);
    for (char& ch : ext) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    if (ext == ".obj") return source;
  }
  if (source.find('/') == std::string::npos && source.find('\\') == std::string::npos &&
      source.find("..") == std::string::npos && !stock_dir.empty()) {
    return stock_dir + "/" + source + "/" + source + ".obj";
  }
  return {};
}

MeshBounds compute_obj_bounds(const std::string& obj_path) {
  MeshBounds out;
  if (obj_path.empty()) return out;
  std::ifstream in(obj_path);
  if (!in) return out;
  const float inf = std::numeric_limits<float>::infinity();
  Vec3 lo{inf, inf, inf};
  Vec3 hi{-inf, -inf, -inf};
  bool found = false;
  std::string line;
  while (std::getline(in, line)) {
    size_t i = 0;
    while (i < line.size() && (line[i] == ' ' || line[i] == '\t')) ++i;
    if (i + 2 >= line.size() || line[i] != 'v') continue;
    if (line[i + 1] != ' ' && line[i + 1] != '\t') continue;
    float x = 0.f, y = 0.f, z = 0.f;
    if (std::sscanf(line.c_str() + i + 1, "%f %f %f", &x, &y, &z) != 3) continue;
    if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) continue;
    lo.x = std::min(lo.x, x);
    lo.y = std::min(lo.y, y);
    lo.z = std::min(lo.z, z);
    hi.x = std::max(hi.x, x);
    hi.y = std::max(hi.y, y);
    hi.z = std::max(hi.z, z);
    found = true;
  }
  if (found) {
    out.valid = true;
    out.min = lo;
    out.max = hi;
  }
  return out;
}

void compute_model_collider(const std::string& source, Vec3 scale, Vec3* half_extents_out,
                            float* bottom_offset_y_out, const std::string& stock_dir) {
  const Vec3 abs_scale{std::fabs(scale.x), std::fabs(scale.y), std::fabs(scale.z)};
  Vec3 half = abs_scale * 0.5f;
  float bottom = half.y;
  const std::string obj_path = resolve_obj_path(source, stock_dir);
  const MeshBounds bounds = compute_obj_bounds(obj_path);
  if (bounds.valid) {
    half = {
        (bounds.max.x - bounds.min.x) * 0.5f * abs_scale.x,
        (bounds.max.y - bounds.min.y) * 0.5f * abs_scale.y,
        (bounds.max.z - bounds.min.z) * 0.5f * abs_scale.z,
    };
    bottom = (scale.y >= 0.f) ? (-bounds.min.y * scale.y) : (bounds.max.y * abs_scale.y);
  }
  if (half_extents_out) *half_extents_out = half;
  if (bottom_offset_y_out) *bottom_offset_y_out = bottom;
}

}  // namespace sf
