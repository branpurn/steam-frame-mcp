#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace sf {

constexpr int kHeadsetViewActiveWidth = 1920;
constexpr int kHeadsetViewActiveHeight = 1080;
constexpr int kHeadsetViewBufferWidth = 2048;
constexpr int kHeadsetViewBufferHeight = 1280;
// Hardware-verified IVRScreenshots preview size on Steam Frame (SteamVR 2.19.7).
constexpr int kVrScreenshotPreviewWidth = 960;
constexpr int kVrScreenshotPreviewHeight = 1080;
constexpr int kVrScreenshotStereoWidth = 1920;
constexpr int kVrScreenshotWaitMs = 2000;
constexpr int kVrScreenshotPollMs = 25;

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

// Deterministic 960x1080 non-blank RGB gradient used by the mock VR screenshot path.
RgbaImage mock_vr_screenshot_pattern();

// Side-by-side 1920x1080 stereo: left half is the preview pattern, right half is
// the same pattern shifted 16 px left (positive disparity for tests).
RgbaImage mock_vr_stereo_pattern();

// `<stem>_stereo.png` next to a preview PNG path.
std::string stereo_sidecar_path(const std::string& preview_path);

bool write_png_rgba(const std::string& path, int width, int height, const uint8_t* rgba,
                    std::string* error);

// Read width/height from an 8-bit PNG IHDR without decoding pixels.
bool png_ihdr_size(const std::string& path, int* width, int* height);

// Poll until path exists and its size is stable across two consecutive checks.
bool wait_for_stable_file(const std::string& path, int timeout_ms = kVrScreenshotWaitMs,
                          int interval_ms = kVrScreenshotPollMs);

// Unique directory under $XDG_RUNTIME_DIR/steam-frame-mcp or /tmp/steam-frame-mcp-ss-XXXXXX.
bool make_screenshot_temp_dir(std::string* dir, std::string* error);

// Move preview.png onto dest (copy+remove if rename spans filesystems).
bool install_screenshot_png(const std::string& preview_png, const std::string& dest,
                            std::string* error);

// Delete preview/stereo PNGs and the temp dir once the stereo file finishes (or times out).
void schedule_screenshot_cleanup(const std::string& dir, const std::string& preview_png,
                                 const std::string& stereo_png,
                                 int timeout_ms = kVrScreenshotWaitMs);

// Wait for `<preview_base>.png` to stabilize, install it at output_path, then clean temps.
// `preview_base` and `vr_base` are paths WITHOUT the `.png` suffix (OpenVR appends it).
// When `defer_cleanup` is true, stereo PNG removal runs in a background thread so the
// ~200 ms late VR image never blocks the preview return path.
bool settle_vr_screenshot(const std::string& preview_base, const std::string& vr_base,
                          const std::string& dir, const std::string& output_path, int* width,
                          int* height, std::string* error, bool defer_cleanup = true,
                          bool keep_stereo = false, std::string* stereo_out = nullptr);

}  // namespace sf
