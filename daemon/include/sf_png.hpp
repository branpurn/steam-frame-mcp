#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace sf {

constexpr int kHeadsetViewActiveWidth = 1920;
constexpr int kHeadsetViewActiveHeight = 1080;
constexpr int kHeadsetViewBufferWidth = 2048;
constexpr int kHeadsetViewBufferHeight = 1280;

struct RgbaImage {
  int width = 0;
  int height = 0;
  std::vector<uint8_t> rgba;
};

// True when RGB is near-black or dark navy (SteamVR idle HeadsetView).
bool is_letterbox_color(uint8_t r, uint8_t g, uint8_t b);

// True when every pixel's RGB stays within `threshold` of a single color.
bool rgba_is_uniform(const uint8_t* rgba, int width, int height, int threshold = 10);

// Crop uniform black/navy letterbox. Returns the original bounds when already tight
// or when the frame is blank. Snaps to 1920x1080 when that active region is present.
RgbaImage crop_letterbox(const uint8_t* rgba, int width, int height);

// Deterministic mock mixed-reality test pattern: 2048x1280 navy letterbox around
// a 1920x1080 RGB gradient (used when SF_MOCK_OPENVR=ON).
RgbaImage mock_headset_view_pattern();

bool write_png_rgba(const std::string& path, int width, int height, const uint8_t* rgba,
                    std::string* error);

}  // namespace sf
