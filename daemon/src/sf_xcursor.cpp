#include "sf_xcursor.hpp"

#include <algorithm>
#include <cstdlib>
#include <fstream>
#include <iterator>

namespace sf {
namespace {

uint32_t read_u32(const uint8_t* data, size_t size, size_t offset, bool* ok) {
  if (offset + 4 > size) {
    if (ok) *ok = false;
    return 0;
  }
  return static_cast<uint32_t>(data[offset]) | (static_cast<uint32_t>(data[offset + 1]) << 8) |
         (static_cast<uint32_t>(data[offset + 2]) << 16) |
         (static_cast<uint32_t>(data[offset + 3]) << 24);
}

uint8_t unpremultiply(uint8_t channel, uint8_t alpha) {
  if (alpha == 0) return 0;
  if (alpha == 255) return channel;
  const int value = (static_cast<int>(channel) * 255 + alpha / 2) / alpha;
  return static_cast<uint8_t>(std::min(255, value));
}

bool file_readable(const std::string& path) {
  std::ifstream in(path, std::ios::binary);
  return static_cast<bool>(in);
}

}  // namespace

bool parse_xcursor(const uint8_t* data, size_t size, XcursorImage* out, std::string* error) {
  if (!data || !out) {
    if (error) *error = "invalid xcursor buffer";
    return false;
  }
  bool ok = true;
  if (size < 16 || data[0] != 'X' || data[1] != 'c' || data[2] != 'u' || data[3] != 'r') {
    if (error) *error = "not an Xcursor file";
    return false;
  }
  const uint32_t header = read_u32(data, size, 4, &ok);
  const uint32_t ntoc = read_u32(data, size, 12, &ok);
  if (!ok || header < 16 || ntoc == 0 || ntoc > 4096) {
    if (error) *error = "invalid Xcursor header";
    return false;
  }

  bool found = false;
  XcursorImage best;
  for (uint32_t i = 0; i < ntoc; ++i) {
    const size_t toc = static_cast<size_t>(header) + static_cast<size_t>(i) * 12u;
    const uint32_t type = read_u32(data, size, toc, &ok);
    const uint32_t subtype = read_u32(data, size, toc + 4, &ok);
    const uint32_t position = read_u32(data, size, toc + 8, &ok);
    if (!ok) {
      if (error) *error = "truncated Xcursor TOC";
      return false;
    }
    if (type != kXcursorImageType) continue;
    const size_t chunk = position;
    const uint32_t chunk_header = read_u32(data, size, chunk, &ok);
    const uint32_t chunk_type = read_u32(data, size, chunk + 4, &ok);
    const uint32_t width = read_u32(data, size, chunk + 16, &ok);
    const uint32_t height = read_u32(data, size, chunk + 20, &ok);
    const uint32_t xhot = read_u32(data, size, chunk + 24, &ok);
    const uint32_t yhot = read_u32(data, size, chunk + 28, &ok);
    if (!ok || chunk_type != kXcursorImageType || chunk_header < 36 || width == 0 || height == 0 ||
        width > 1024 || height > 1024) {
      continue;
    }
    const size_t pixels_off = chunk + chunk_header;
    const size_t pixel_count = static_cast<size_t>(width) * static_cast<size_t>(height);
    if (pixels_off + pixel_count * 4u > size) continue;

    XcursorImage image;
    image.texture.width = static_cast<int>(width);
    image.texture.height = static_cast<int>(height);
    image.texture.rgba.resize(pixel_count * 4u);
    image.xhot = static_cast<int>(xhot);
    image.yhot = static_cast<int>(yhot);
    image.nominal_size = subtype;
    for (size_t p = 0; p < pixel_count; ++p) {
      const size_t src = pixels_off + p * 4u;
      const uint8_t b = data[src + 0];
      const uint8_t g = data[src + 1];
      const uint8_t r = data[src + 2];
      const uint8_t a = data[src + 3];
      image.texture.rgba[p * 4u + 0] = unpremultiply(r, a);
      image.texture.rgba[p * 4u + 1] = unpremultiply(g, a);
      image.texture.rgba[p * 4u + 2] = unpremultiply(b, a);
      image.texture.rgba[p * 4u + 3] = a;
    }
    if (!found || image.texture.width > best.texture.width ||
        (image.texture.width == best.texture.width && image.nominal_size > best.nominal_size)) {
      best = std::move(image);
      found = true;
    }
  }
  if (!found) {
    if (error) *error = "Xcursor file has no image chunks";
    return false;
  }
  *out = std::move(best);
  return true;
}

bool load_xcursor_file(const std::string& path, XcursorImage* out, std::string* error) {
  std::ifstream in(path, std::ios::binary);
  if (!in) {
    if (error) *error = "unable to open cursor file";
    return false;
  }
  std::vector<uint8_t> data((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
  return parse_xcursor(data.data(), data.size(), out, error);
}

std::vector<std::string> cursor_search_paths() {
  std::vector<std::string> paths;
  if (const char* override_path = std::getenv("SF_CURSOR_PATH")) {
    if (override_path[0] != '\0') paths.emplace_back(override_path);
  }
  paths.emplace_back("/usr/share/icons/steam/cursors/left_ptr");
  paths.emplace_back("/usr/share/icons/steam/cursors/default");
  paths.emplace_back("/usr/share/icons/breeze_cursors/cursors/left_ptr");
  paths.emplace_back("/usr/share/icons/breeze_cursors/cursors/default");
  paths.emplace_back("/usr/share/icons/Breeze_Snow/cursors/left_ptr");
  paths.emplace_back("/usr/share/icons/default/cursors/left_ptr");
  paths.emplace_back("/usr/share/icons/Adwaita/cursors/left_ptr");
  return paths;
}

bool load_system_cursor(XcursorImage* out, std::string* used_path) {
  for (const std::string& path : cursor_search_paths()) {
    if (!file_readable(path)) continue;
    if (load_xcursor_file(path, out, nullptr)) {
      if (used_path) *used_path = path;
      return true;
    }
  }
  return false;
}

}  // namespace sf
