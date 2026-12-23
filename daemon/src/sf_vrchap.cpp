#include "sf_vr.hpp"

#include "sf_json.hpp"

#include <algorithm>
#include <fstream>
#include <sstream>

namespace sf {

bool chaperone_looks_like_standby_stub(float width, float depth) {
  return width > 0.f && depth > 0.f && width <= 1.05f && depth <= 1.05f;
}

bool parse_vrchap(const std::string& text, ChaperoneBounds* out, std::string* error) {
  if (!out) return false;
  std::string parse_error;
  Json root = Json::parse(text, &parse_error);
  if (!root.is_object()) {
    if (error) *error = parse_error.empty() ? "invalid vrchap json" : parse_error;
    return false;
  }
  const Json& universes = root.at("universes");
  if (!universes.is_array() || universes.items().empty()) {
    if (error) *error = "vrchap missing universes";
    return false;
  }
  const Json& uni = universes.items().front();
  float width = 2.f;
  float depth = 2.f;
  if (uni.at("play_area").is_array() && uni.at("play_area").items().size() >= 2) {
    width = static_cast<float>(uni.at("play_area").items()[0].as_number(2.0));
    depth = static_cast<float>(uni.at("play_area").items()[1].as_number(2.0));
  }

  bool any = false;
  float min_x = 0, max_x = 0, min_z = 0, max_z = 0;
  const Json& bounds = uni.at("collision_bounds");
  if (bounds.is_array()) {
    for (const Json& quad : bounds.items()) {
      if (!quad.is_array()) continue;
      for (const Json& v : quad.items()) {
        if (!v.is_array() || v.items().size() < 3) continue;
        const float x = static_cast<float>(v.items()[0].as_number());
        const float z = static_cast<float>(v.items()[2].as_number());
        if (!any) {
          min_x = max_x = x;
          min_z = max_z = z;
          any = true;
        } else {
          min_x = std::min(min_x, x);
          max_x = std::max(max_x, x);
          min_z = std::min(min_z, z);
          max_z = std::max(max_z, z);
        }
      }
    }
  }

  *out = chaperone_from_play_area(width, depth);
  if (any) {
    out->min_x = min_x;
    out->max_x = max_x;
    out->min_z = min_z;
    out->max_z = max_z;
    out->valid = true;
  }
  return out->valid;
}

bool load_vrchap_file(const std::string& path, ChaperoneBounds* out, std::string* error) {
  std::ifstream in(path);
  if (!in) {
    if (error) *error = "unable to open vrchap file";
    return false;
  }
  std::ostringstream ss;
  ss << in.rdbuf();
  return parse_vrchap(ss.str(), out, error);
}

}  // namespace sf
