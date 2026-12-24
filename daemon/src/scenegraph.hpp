#pragma once

#include "ivrmailbox.hpp"
#include "sf_json.hpp"
#include "sf_math.hpp"
#include "sf_vr.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace sf {

constexpr const char* kSceneGraphOverlayKey = "steam.frame.mcp.scenegraph";
constexpr const char* kSceneGraphOverlayName = "Frame MCP SceneGraph";
constexpr const char* kSceneGraphMailboxName = "steam_frame_mcp_sg";
constexpr const char* kSceneGraphCompositorMailbox = "vrcompositor_systemlayer";
constexpr int kSceneGraphRootSgid = 910001;

struct Model3D {
  std::string id;
  std::string source;
  Vec3 position{0.f, 1.4f, -1.f};
  Vec3 scale{0.2f, 0.2f, 0.2f};
  Quat rotation{};
  std::string color;
  bool solid = false;
  float opacity = 1.f;
  bool wireframe = false;
  bool helper = false;
  bool physics = false;
  float mass = 1.f;
  float restitution = 0.45f;
  float friction = 0.6f;
  Vec3 velocity{};
  bool sleeping = false;
  std::string grabbed_by;
  Vec3 grab_local_pos;
  Quat grab_local_rot{};
  Vec3 grab_vel_smooth;
  bool ray_grabbed = false;
  Vec3 half_extents{0.1f, 0.1f, 0.1f};
  float bottom_offset_y = 0.1f;
  bool has_bounds = false;
  Vec3 published_position;
  Quat published_rotation{};
  bool published_pose_valid = false;
  int transform_sgid = 0;
  int rendermodel_sgid = 0;
};

struct ModelSpawnSpec {
  std::string id;
  std::string source;
  Vec3 position{0.f, 1.4f, -1.f};
  Vec3 scale{0.2f, 0.2f, 0.2f};
  Quat rotation{};
  std::string color;
  bool solid = false;
  float opacity = 1.f;
  bool wireframe = false;
  bool helper = false;
  bool physics = false;
  float mass = 1.f;
  float restitution = 0.45f;
  float friction = 0.6f;
  Vec3 velocity{};
  bool has_position = false;
  bool has_scale = false;
  bool has_rotation = false;
  bool has_color = false;
  bool has_solid = false;
  bool has_opacity = false;
  bool has_wireframe = false;
  bool has_source = false;
  bool has_helper = false;
  bool has_physics = false;
  bool has_mass = false;
  bool has_restitution = false;
  bool has_friction = false;
  bool has_velocity = false;
};

// In-memory IVRMailbox_002 stand-in used when SF_MOCK_OPENVR=ON or the live
// interface is missing. Concrete type is destroyed directly (base has no
// virtual destructor).
class MockMailbox : public IVRMailbox {
 public:
  int RegisterMailbox(const char* name, uint64_t* handleOut, char* resolvedNameOut,
                      uint32_t len) override;
  int UnregisterMailbox(uint64_t handle) override;
  int SendMessage(uint64_t senderHandle, const char* destMailbox, const char* payload) override;
  int GetNextMessage(uint64_t handle, char* buf, uint32_t bufLen, uint32_t* sizeOut) override;

  const std::string& last_payload() const { return last_payload_; }
  const std::string& last_dest() const { return last_dest_; }
  const std::string& last_name() const { return last_name_; }
  uint64_t last_handle() const { return last_handle_; }
  int send_count() const { return send_count_; }
  bool registered() const { return registered_; }

 private:
  bool registered_ = false;
  uint64_t last_handle_ = 0;
  uint64_t next_handle_ = 1;
  std::string last_name_;
  std::string last_dest_;
  std::string last_payload_;
  std::string pending_message_;
  int send_count_ = 0;
};

class SceneGraphManager {
 public:
  explicit SceneGraphManager(VrBackend* backend = nullptr);
  ~SceneGraphManager();

  SceneGraphManager(const SceneGraphManager&) = delete;
  SceneGraphManager& operator=(const SceneGraphManager&) = delete;

  void bind_mailbox(IVRMailbox* mailbox);
  IVRMailbox* mailbox() const { return mailbox_; }
  MockMailbox& mock_mailbox() { return mock_; }
  const MockMailbox& mock_mailbox() const { return mock_; }

  Json spawn_3d_model(const Json& params);
  Json spawn_3d_model(const ModelSpawnSpec& spec);
  Json update_3d_model(const Json& params);
  Json remove_3d_model(const Json& params);
  Json remove_3d_model(const std::string& id);
  Json clear_3d_models();
  Json list_models() const;
  Json model_json(const Model3D& model) const;

  const std::vector<Model3D>& models() const { return models_; }
  std::vector<Model3D>& mutable_models() { return models_; }
  bool publish_now(std::string* error = nullptr) { return publish(error); }
  void remove_helpers_with_prefix(const std::string& prefix);
  const std::string& last_payload() const { return last_payload_; }
  const std::vector<int>& last_retired_sgids() const { return last_retired_; }
  bool mailbox_available() const { return mailbox_ok_; }
  bool using_fallback() const { return !mailbox_ok_; }
  int last_send_rc() const { return last_send_rc_; }

  void shutdown();

 private:
  ModelSpawnSpec parse_spawn(const Json& params, bool for_update) const;
  bool parse_scale(const Json& value, Vec3* out) const;
  bool parse_rotation(const Json& params, Quat* out) const;
  std::string parse_color(const Json& params) const;
  std::string next_id();
  Model3D* find_model(const std::string& id);
  const Model3D* find_model(const std::string& id) const;
  Json build_payload(const std::vector<int>& retired) const;
  Json transform_node(const Model3D& model) const;
  Json rendermodel_node(const Model3D& model) const;
  bool ensure_ready(std::string* error);
  bool publish(std::string* error);
  void retire_model_sgids(const Model3D& model);

  VrBackend* backend_ = nullptr;
  MockMailbox mock_;
  IVRMailbox* mailbox_ = nullptr;
  uint64_t mailbox_handle_ = 0;
  bool mailbox_ok_ = false;
  bool overlay_created_ = false;
  bool ever_published_ = false;
  bool shutdown_ = false;
  int next_sgid_ = kSceneGraphRootSgid + 1;
  int next_id_ = 1;
  std::vector<Model3D> models_;
  std::vector<int> pending_retired_;
  std::vector<int> last_retired_;
  std::string last_payload_;
  int last_send_rc_ = 0;
};

// Real OpenVR build: vr::VR_GetGenericInterface("IVRMailbox_002"). Stub returns nullptr.
IVRMailbox* openvr_mailbox_interface();

bool is_scenegraph_overlay_key(const std::string& key);

}  // namespace sf
