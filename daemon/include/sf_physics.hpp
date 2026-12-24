#pragma once

#include "sf_spatial.hpp"
#include "sf_surface.hpp"

#include <vector>

namespace sf {

constexpr float kPhysicsGravity = -9.81f;
constexpr float kPhysicsSleepSpeed = 0.04f;
constexpr float kPhysicsSoftWallRestitution = 0.35f;
constexpr float kControllerPokeRadius = 0.03f;
constexpr unsigned short kHapticCaptureDurationUs = 2500;

struct PhysicsBody {
  Vec3 position;
  Vec3 velocity;
  Vec3 half_extents{0.1f, 0.1f, 0.1f};
  float mass = 1.f;
  float restitution = 0.45f;
  float friction = 0.6f;
  bool enabled = false;
  bool sleeping = false;
};

struct ControllerKinematic {
  bool connected = false;
  Vec3 position;
  Vec3 velocity;
  Vec3 direction{0.f, 0.f, -1.f};
};

struct PhysicsWorld {
  float gravity = kPhysicsGravity;
  float floor_y = 0.f;
  std::vector<Surface> surfaces;
  ChaperoneBounds chaperone;
};

void apply_impulse(PhysicsBody* body, Vec3 impulse);
void physics_step(PhysicsBody* body, float dt, const PhysicsWorld& world,
                  const std::vector<ControllerKinematic>& controllers);
bool point_in_play_area(Vec3 p, const ChaperoneBounds& bounds);

}  // namespace sf
