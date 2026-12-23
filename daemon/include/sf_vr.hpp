#pragma once

#include "sf_math.hpp"
#include "sf_spatial.hpp"

#include <memory>
#include <string>
#include <vector>

namespace sf {

struct PoseSample {
  bool valid = false;
  Vec3 position;
  Quat orientation;
  Mat34 matrix;
};

struct ControllerSample {
  std::string role;  // left, right, unknown
  PoseSample pose;
};

struct OverlaySample {
  std::string key;
  std::string name;
  bool visible = false;
  float width_m = 1.f;
  std::string transform_type;  // Absolute, DashboardTab, ...
  PoseSample pose;             // from GetTransformForOverlayCoordinates center
  bool used_overlay_coordinates = true;
};

struct OverlayTexture {
  int width = 0;
  int height = 0;
  std::vector<uint8_t> rgba;  // width * height * 4
};

class VrBackend {
 public:
  virtual ~VrBackend() = default;
  virtual bool init(std::string* error) = 0;
  virtual void shutdown() = 0;
  virtual bool ready() const = 0;
  virtual const char* name() const = 0;

  virtual PoseSample hmd_pose() = 0;
  virtual std::vector<ControllerSample> controllers() = 0;
  virtual ChaperoneBounds chaperone(bool* used_file_fallback) = 0;
  virtual std::vector<OverlaySample> overlays() = 0;

  virtual bool create_overlay(const std::string& key, const std::string& name, float width_m,
                              std::string* error) = 0;
  virtual bool set_overlay_texture(const std::string& key, const OverlayTexture& tex,
                                   std::string* error) = 0;
  virtual bool set_overlay_transform(const std::string& key, const Mat34& transform,
                                     std::string* error) = 0;
  virtual bool show_overlay(const std::string& key, bool visible, std::string* error) = 0;
  virtual bool destroy_overlay(const std::string& key) = 0;
};

std::unique_ptr<VrBackend> make_mock_backend();
std::unique_ptr<VrBackend> make_openvr_backend();

// Parse chaperone_info.vrchap JSON text into standing-space AABB.
bool parse_vrchap(const std::string& text, ChaperoneBounds* out, std::string* error);
bool load_vrchap_file(const std::string& path, ChaperoneBounds* out, std::string* error);
bool chaperone_looks_like_standby_stub(float width, float depth);

}  // namespace sf
