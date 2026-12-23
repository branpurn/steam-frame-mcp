#pragma once

#include "sf_vr.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace sf {

constexpr uint32_t kXcursorImageType = 0xfffd0002u;

struct XcursorImage {
  OverlayTexture texture;
  int xhot = 0;
  int yhot = 0;
  uint32_t nominal_size = 0;
};

// Parse an Xcursor file buffer. Picks the largest image chunk and converts
// premultiplied ARGB pixels to straight RGBA.
bool parse_xcursor(const uint8_t* data, size_t size, XcursorImage* out, std::string* error = nullptr);
bool load_xcursor_file(const std::string& path, XcursorImage* out, std::string* error = nullptr);

// SF_CURSOR_PATH first, then standard KDE/SteamOS cursor locations.
std::vector<std::string> cursor_search_paths();
bool load_system_cursor(XcursorImage* out, std::string* used_path = nullptr);

}  // namespace sf
