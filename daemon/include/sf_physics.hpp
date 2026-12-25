#pragma once

#include "sf_spatial.hpp"
#include "sf_surface.hpp"

#include <string>
#include <vector>

namespace sf {

constexpr float kPhysicsGravity = -9.81f;
constexpr float kPhysicsSleepSpeed = 0.04f;
constexpr float kPhysicsSoftWallRestitution = 0.35f;
constexpr float kControllerPokeRadius = 0.03f;
constexpr float kControllerPokeSpeed = 0.05f;
constexpr float kGrabReachM = 0.14f;
constexpr float kGrabTrigger = 0.65f;
constexpr float kGrabVelTauS = 0.05f;
constexpr float kGripGestureEngage = 0.6f;
constexpr float kGripGestureRelease = 0.4f;
constexpr float kPhysicsPublishPosEpsM = 0.0005f;
constexpr float kPhysicsPublishAngEpsRad = 0.5f * 0.017453292519943295f;
constexpr float kPhysicsPublishMinDt = 1.f / 60.f;
constexpr float kChaperoneCacheRefreshS = 2.f;
constexpr unsigned short kHapticCaptureDurationUs = 2500;
constexpr unsigned short kHapticGrabDurationUs = 1500;
constexpr unsigned short kHapticReleaseDurationUs = 800;

struct MeshBounds {
  bool valid = false;
  Vec3 min;
  Vec3 max;
};

struct PhysicsBody {
  Vec3 position;
  Vec3 velocity;
  Quat rotation{};
  Vec3 half_extents{0.1f, 0.1f, 0.1f};
  float bottom_offset_y = 0.1f;
  bool has_bottom_offset = false;
  float mass = 1.f;
  float restitution = 0.45f;
  float friction = 0.6f;
  bool enabled = false;
  bool sleeping = false;
  std::string grabbed_by;
  Vec3 grab_local_pos;
  Quat grab_local_rot{};
  Vec3 grab_vel_smooth;
};

struct ControllerKinematic {
  bool connected = false;
  std::string role;
  Vec3 position;
  Vec3 velocity;
  Vec3 direction{0.f, 0.f, -1.f};
  Quat orientation{};
  bool grip = false;
  float grip_value = 0.f;
  bool grip_held = false;
  float trigger_value = 0.f;
  bool outline_dragging = false;
  bool ray_dragging = false;
};

// Per-hand analog squeeze hysteresis. Analog engage/release on axis 2; binary
// `grip` click is a fallback only for controllers that never report analog pull.
struct GripGestureState {
  bool held = false;
  bool used_binary_fallback = false;
  bool saw_analog = false;
};

struct PhysicsWorld {
  float gravity = kPhysicsGravity;
  float floor_y = 0.f;
  std::vector<Surface> surfaces;
  ChaperoneBounds chaperone;
};

void apply_impulse(PhysicsBody* body, Vec3 impulse);
void physics_step(PhysicsBody* body, float dt, const PhysicsWorld& world,
                  const std::vector<ControllerKinematic>& controllers,
                  std::vector<std::string>* claimed_hands = nullptr);
bool point_in_play_area(Vec3 p, const ChaperoneBounds& bounds);
float aabb_surface_distance(Vec3 center, Vec3 half, Vec3 point);
bool controller_wants_grab(const ControllerKinematic& c);
bool update_grip_gesture(GripGestureState* state, float grip_value, bool grip_pressed);

std::string resolve_obj_path(
    const std::string& source,
    const std::string& stock_dir = "/opt/steamvr/resources/rendermodels");
MeshBounds compute_obj_bounds(const std::string& obj_path);
void compute_model_collider(
    const std::string& source, Vec3 scale, Vec3* half_extents_out, float* bottom_offset_y_out,
    const std::string& stock_dir = "/opt/steamvr/resources/rendermodels");

}  // namespace sf
