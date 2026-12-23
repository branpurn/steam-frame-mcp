#include "sf_vr.hpp"

#include "sf_json.hpp"

#include <algorithm>
#include <fstream>
#include <sstream>

namespace sf {
namespace {

struct UniverseCandidate {
  const Json* uni = nullptr;
  float width = 2.f;
  float depth = 2.f;
  int quads = 0;
  bool stub = false;
};

UniverseCandidate score_universe(const Json& uni) {
  UniverseCandidate c;
  c.uni = &uni;
  if (uni.at("play_area").is_array() && uni.at("play_area").items().size() >= 2) {
    c.width = static_cast<float>(uni.at("play_area").items()[0].as_number(2.0));
    c.depth = static_cast<float>(uni.at("play_area").items()[1].as_number(2.0));
  }
  if (uni.at("collision_bounds").is_array()) {
    c.quads = static_cast<int>(uni.at("collision_bounds").items().size());
  }
  c.stub = chaperone_looks_like_standby_stub(c.width, c.depth);
  return c;
}

bool better_universe(const UniverseCandidate& a, const UniverseCandidate& b) {
  if (a.stub != b.stub) return !a.stub && b.stub;
  const float area_a = a.width * a.depth;
  const float area_b = b.width * b.depth;
  if (area_a != area_b) return area_a > area_b;
  return a.quads > b.quads;
}

const Json* select_vrchap_universe(const Json& universes) {
  const UniverseCandidate* best = nullptr;
  UniverseCandidate storage_best;
  for (const Json& uni : universes.items()) {
    if (!uni.is_object()) continue;
    UniverseCandidate scored = score_universe(uni);
    if (!best || better_universe(scored, *best)) {
      storage_best = scored;
      storage_best.uni = &uni;
      best = &storage_best;
    }
  }
  return best ? best->uni : nullptr;
}

bool parse_universe(const Json& uni, ChaperoneBounds* out) {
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

}  // namespace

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
  const Json* uni = select_vrchap_universe(universes);
  if (!uni) {
    if (error) *error = "vrchap missing universes";
    return false;
  }
  return parse_universe(*uni, out);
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
