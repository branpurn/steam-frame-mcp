#include "sf_physics.hpp"

#include <algorithm>
#include <cmath>
#include <string>

namespace sf {
namespace {

void apply_support_friction(PhysicsBody* b, float dt) {
  const float damp = clampf(1.f - b->friction * 8.f * dt, 0.f, 1.f);
  b->velocity.x *= damp;
  b->velocity.z *= damp;
}

bool on_floor(const PhysicsBody& b, Vec3 half, float floor_y) {
  return (b.position.y - half.y) <= floor_y + 0.002f;
}

bool on_surface_top(const PhysicsBody& b, Vec3 half, const Surface& s) {
  const float top = s.center.y;
  const float bottom = b.position.y - half.y;
  if (std::fabs(bottom - top) > 0.02f) return false;
  Vec3 probe = b.position;
  probe.y = top;
  return surface_contains_xz(s, probe, 0.05f);
}

void collide_floor(PhysicsBody* b, Vec3 half, float floor_y, float dt) {
  const float bottom = b->position.y - half.y;
  if (bottom >= floor_y) return;
  b->position.y = floor_y + half.y;
  if (b->velocity.y < 0.f) {
    b->velocity.y = -b->velocity.y * b->restitution;
    if (std::fabs(b->velocity.y) < 0.12f) b->velocity.y = 0.f;
  }
  apply_support_friction(b, dt);
}

void collide_surface(PhysicsBody* b, Vec3 half, const Surface& s, float dt) {
  Vec3 probe = b->position;
  probe.y = s.center.y;
  const Vec3 local = surface_local_xz(s, probe);
  const float hx = s.width_m * 0.5f + half.x * 0.25f;
  const float hz = s.depth_m * 0.5f + half.z * 0.25f;
  if (std::fabs(local.x) > hx || std::fabs(local.z) > hz) return;
  const float top = s.center.y;
  const float bottom = b->position.y - half.y;
  if (bottom > top + 0.02f) return;
  if (b->position.y + half.y < top) return;
  if (b->velocity.y > 0.25f && bottom > top) return;
  b->position.y = top + half.y;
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

bool try_grab(PhysicsBody* body, Vec3 half, const std::vector<ControllerKinematic>& controllers,
              std::vector<std::string>* claimed_hands) {
  const ControllerKinematic* best = nullptr;
  float best_d = kGrabReachM + 1.f;
  for (const auto& c : controllers) {
    if (!controller_wants_grab(c)) continue;
    if (role_claimed(claimed_hands, c.role)) continue;
    const float d = aabb_surface_distance(body->position, half, c.position);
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

bool controller_wants_grab(const ControllerKinematic& c) {
  if (!c.connected || c.outline_dragging) return false;
  return c.grip || c.trigger_value >= kGrabTrigger;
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
  half.x = std::max(half.x, 0.01f);
  half.y = std::max(half.y, 0.01f);
  half.z = std::max(half.z, 0.01f);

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
  } else if (try_grab(body, half, controllers, claimed_hands)) {
    const ControllerKinematic* hand = find_hand(controllers, body->grabbed_by);
    if (hand) track_grab(body, *hand, dt);
    return;
  }

  for (const auto& c : controllers) {
    if (!c.connected) continue;
    if (controller_wants_grab(c)) continue;
    const float speed = length(c.velocity);
    if (speed <= kControllerPokeSpeed) continue;
    const Vec3 d = c.position - body->position;
    const Vec3 lim = half + Vec3{kControllerPokeRadius, kControllerPokeRadius, kControllerPokeRadius};
    if (std::fabs(d.x) > lim.x || std::fabs(d.y) > lim.y || std::fabs(d.z) > lim.z) continue;
    body->sleeping = false;
    const Vec3 rel = c.velocity - body->velocity;
    body->velocity = body->velocity + rel * 0.85f;
  }

  if (body->sleeping) return;

  body->velocity.y += world.gravity * dt;
  body->position = body->position + body->velocity * dt;

  collide_floor(body, half, world.floor_y, dt);
  for (const auto& s : world.surfaces) collide_surface(body, half, s, dt);
  collide_play_rect(body, half, world.chaperone);

  bool supported = on_floor(*body, half, world.floor_y);
  if (!supported) {
    for (const auto& s : world.surfaces) {
      if (on_surface_top(*body, half, s)) {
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

}  // namespace sf
