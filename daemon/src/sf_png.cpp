#include "sf_png.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <string>
#include <thread>
#include <vector>
#include <zlib.h>
#include <unistd.h>

namespace sf {
namespace {

constexpr uint8_t kPngSig[8] = {137, 80, 78, 71, 13, 10, 26, 10};

void put_be32(std::vector<uint8_t>& out, uint32_t v) {
  out.push_back(static_cast<uint8_t>((v >> 24) & 0xff));
  out.push_back(static_cast<uint8_t>((v >> 16) & 0xff));
  out.push_back(static_cast<uint8_t>((v >> 8) & 0xff));
  out.push_back(static_cast<uint8_t>(v & 0xff));
}

void append_chunk(std::vector<uint8_t>& out, const char type[4], const uint8_t* data,
                  uint32_t len) {
  put_be32(out, len);
  const size_t type_off = out.size();
  out.insert(out.end(), type, type + 4);
  if (len && data) {
    out.insert(out.end(), data, data + len);
  }
  const uLong crc = crc32(crc32(0L, Z_NULL, 0), out.data() + type_off, 4 + len);
  put_be32(out, static_cast<uint32_t>(crc));
}

RgbaImage crop_rect(const uint8_t* src, int sw, int sh, int x, int y, int w, int h) {
  RgbaImage out;
  if (w <= 0 || h <= 0 || x < 0 || y < 0 || x + w > sw || y + h > sh) {
    return out;
  }
  out.width = w;
  out.height = h;
  out.rgba.resize(static_cast<size_t>(w) * static_cast<size_t>(h) * 4u);
  for (int row = 0; row < h; ++row) {
    std::memcpy(out.rgba.data() + static_cast<size_t>(row) * static_cast<size_t>(w) * 4u,
                src + (static_cast<size_t>(y + row) * static_cast<size_t>(sw) + static_cast<size_t>(x)) * 4u,
                static_cast<size_t>(w) * 4u);
  }
  return out;
}

}  // namespace

bool is_letterbox_color(uint8_t r, uint8_t g, uint8_t b) {
  const int mx = std::max({static_cast<int>(r), static_cast<int>(g), static_cast<int>(b)});
  if (mx <= 24) return true;
  const int luma = (static_cast<int>(r) * 3 + static_cast<int>(g) * 6 + static_cast<int>(b)) / 10;
  if (luma <= 48 && b >= r + 8 && b >= g + 8) return true;
  return false;
}

bool rgba_is_uniform(const uint8_t* rgba, int width, int height, int threshold) {
  if (!rgba || width <= 0 || height <= 0) return true;
  int rmin = rgba[0], rmax = rgba[0];
  int gmin = rgba[1], gmax = rgba[1];
  int bmin = rgba[2], bmax = rgba[2];
  const int n = width * height;
  for (int i = 0; i < n; ++i) {
    const uint8_t* p = rgba + static_cast<size_t>(i) * 4u;
    rmin = std::min(rmin, static_cast<int>(p[0]));
    rmax = std::max(rmax, static_cast<int>(p[0]));
    gmin = std::min(gmin, static_cast<int>(p[1]));
    gmax = std::max(gmax, static_cast<int>(p[1]));
    bmin = std::min(bmin, static_cast<int>(p[2]));
    bmax = std::max(bmax, static_cast<int>(p[2]));
    if ((rmax - rmin) > threshold || (gmax - gmin) > threshold || (bmax - bmin) > threshold) {
      return false;
    }
  }
  return true;
}

RgbaImage crop_letterbox(const uint8_t* rgba, int width, int height) {
  RgbaImage full;
  full.width = width;
  full.height = height;
  if (!rgba || width <= 0 || height <= 0) return full;
  full.rgba.assign(rgba, rgba + static_cast<size_t>(width) * static_cast<size_t>(height) * 4u);

  auto at = [&](int x, int y) {
    return rgba + (static_cast<size_t>(y) * static_cast<size_t>(width) + static_cast<size_t>(x)) * 4u;
  };
  const uint8_t* corners[4] = {at(0, 0), at(width - 1, 0), at(0, height - 1), at(width - 1, height - 1)};
  int br = 0, bg = 0, bb = 0;
  for (const uint8_t* c : corners) {
    br += c[0];
    bg += c[1];
    bb += c[2];
  }
  br /= 4;
  bg /= 4;
  bb /= 4;
  if (!is_letterbox_color(static_cast<uint8_t>(br), static_cast<uint8_t>(bg), static_cast<uint8_t>(bb))) {
    return full;
  }

  auto differs = [&](const uint8_t* p) {
    return std::abs(static_cast<int>(p[0]) - br) > 24 || std::abs(static_cast<int>(p[1]) - bg) > 24 ||
           std::abs(static_cast<int>(p[2]) - bb) > 24;
  };

  int minx = width, miny = height, maxx = -1, maxy = -1;
  for (int y = 0; y < height; ++y) {
    for (int x = 0; x < width; ++x) {
      const uint8_t* p = at(x, y);
      if (!differs(p)) continue;
      minx = std::min(minx, x);
      miny = std::min(miny, y);
      maxx = std::max(maxx, x);
      maxy = std::max(maxy, y);
    }
  }
  if (maxx < minx) return full;

  int x = minx;
  int y = miny;
  int w = maxx - minx + 1;
  int h = maxy - miny + 1;

  if (width >= kHeadsetViewActiveWidth && height >= kHeadsetViewActiveHeight &&
      w >= kHeadsetViewActiveWidth - 8 && w <= kHeadsetViewActiveWidth + 8 &&
      h >= kHeadsetViewActiveHeight - 8 && h <= kHeadsetViewActiveHeight + 8) {
    const int cx = x + w / 2;
    const int cy = y + h / 2;
    x = std::clamp(cx - kHeadsetViewActiveWidth / 2, 0, width - kHeadsetViewActiveWidth);
    y = std::clamp(cy - kHeadsetViewActiveHeight / 2, 0, height - kHeadsetViewActiveHeight);
    w = kHeadsetViewActiveWidth;
    h = kHeadsetViewActiveHeight;
  }

  if (x == 0 && y == 0 && w == width && h == height) return full;
  return crop_rect(rgba, width, height, x, y, w, h);
}

RgbaImage mock_headset_view_pattern() {
  RgbaImage img;
  img.width = kHeadsetViewBufferWidth;
  img.height = kHeadsetViewBufferHeight;
  img.rgba.assign(static_cast<size_t>(img.width) * static_cast<size_t>(img.height) * 4u, 0);
  constexpr uint8_t navy[4] = {8, 16, 48, 255};
  for (int i = 0; i < img.width * img.height; ++i) {
    std::memcpy(img.rgba.data() + static_cast<size_t>(i) * 4u, navy, 4);
  }
  constexpr int x0 = (kHeadsetViewBufferWidth - kHeadsetViewActiveWidth) / 2;    // 64
  constexpr int y0 = (kHeadsetViewBufferHeight - kHeadsetViewActiveHeight) / 2;  // 100
  for (int y = 0; y < kHeadsetViewActiveHeight; ++y) {
    for (int x = 0; x < kHeadsetViewActiveWidth; ++x) {
      const int dx = x0 + x;
      const int dy = y0 + y;
      uint8_t* p =
          img.rgba.data() + (static_cast<size_t>(dy) * static_cast<size_t>(img.width) + static_cast<size_t>(dx)) * 4u;
      p[0] = static_cast<uint8_t>(48 + x * 207 / (kHeadsetViewActiveWidth - 1));
      p[1] = static_cast<uint8_t>(48 + y * 207 / (kHeadsetViewActiveHeight - 1));
      p[2] = static_cast<uint8_t>(160 + (x + y) % 80);
      p[3] = 255;
    }
  }
  // Landmark squares so tests can pin corners and the center of the active area.
  auto fill = [&](int cx, int cy, int size, uint8_t r, uint8_t g, uint8_t b) {
    for (int y = cy; y < cy + size; ++y) {
      for (int x = cx; x < cx + size; ++x) {
        uint8_t* p =
            img.rgba.data() + (static_cast<size_t>(y) * static_cast<size_t>(img.width) + static_cast<size_t>(x)) * 4u;
        p[0] = r;
        p[1] = g;
        p[2] = b;
        p[3] = 255;
      }
    }
  };
  fill(x0, y0, 8, 255, 0, 0);
  fill(x0 + kHeadsetViewActiveWidth - 8, y0, 8, 0, 255, 0);
  fill(x0, y0 + kHeadsetViewActiveHeight - 8, 8, 0, 0, 255);
  fill(x0 + kHeadsetViewActiveWidth / 2 - 4, y0 + kHeadsetViewActiveHeight / 2 - 4, 8, 255, 255, 0);
  return img;
}

RgbaImage mock_vr_screenshot_pattern() {
  RgbaImage img;
  img.width = kVrScreenshotPreviewWidth;
  img.height = kVrScreenshotPreviewHeight;
  img.rgba.resize(static_cast<size_t>(img.width) * static_cast<size_t>(img.height) * 4u);
  for (int y = 0; y < img.height; ++y) {
    for (int x = 0; x < img.width; ++x) {
      uint8_t* p =
          img.rgba.data() + (static_cast<size_t>(y) * static_cast<size_t>(img.width) + static_cast<size_t>(x)) * 4u;
      p[0] = static_cast<uint8_t>(32 + x * 223 / (img.width - 1));
      p[1] = static_cast<uint8_t>(32 + y * 223 / (img.height - 1));
      p[2] = static_cast<uint8_t>(80 + (x + y) % 120);
      p[3] = 255;
    }
  }
  return img;
}

RgbaImage mock_vr_stereo_pattern() {
  RgbaImage left = mock_vr_screenshot_pattern();
  RgbaImage img;
  img.width = kVrScreenshotStereoWidth;
  img.height = kVrScreenshotPreviewHeight;
  img.rgba.resize(static_cast<size_t>(img.width) * static_cast<size_t>(img.height) * 4u);
  constexpr int kShift = 16;
  const int half = left.width;
  for (int y = 0; y < img.height; ++y) {
    for (int x = 0; x < half; ++x) {
      const size_t src = (static_cast<size_t>(y) * static_cast<size_t>(half) + static_cast<size_t>(x)) * 4u;
      const size_t dst_l = (static_cast<size_t>(y) * static_cast<size_t>(img.width) + static_cast<size_t>(x)) * 4u;
      std::memcpy(img.rgba.data() + dst_l, left.rgba.data() + src, 4);
      int sx = x + kShift;
      if (sx >= half) sx = half - 1;
      const size_t src_r =
          (static_cast<size_t>(y) * static_cast<size_t>(half) + static_cast<size_t>(sx)) * 4u;
      const size_t dst_r =
          (static_cast<size_t>(y) * static_cast<size_t>(img.width) + static_cast<size_t>(half + x)) * 4u;
      std::memcpy(img.rgba.data() + dst_r, left.rgba.data() + src_r, 4);
    }
  }
  return img;
}

std::string stereo_sidecar_path(const std::string& preview_path) {
  if (preview_path.empty()) return {};
  std::filesystem::path p(preview_path);
  return (p.parent_path() / (p.stem().string() + "_stereo.png")).string();
}

bool write_png_rgba(const std::string& path, int width, int height, const uint8_t* rgba,
                    std::string* error) {
  if (path.empty() || !rgba || width <= 0 || height <= 0) {
    if (error) *error = "invalid png arguments";
    return false;
  }
  std::error_code ec;
  std::filesystem::path out(path);
  if (out.has_parent_path()) {
    std::filesystem::create_directories(out.parent_path(), ec);
  }

  const int stride = width * 4;
  std::vector<uint8_t> raw(static_cast<size_t>(height) * static_cast<size_t>(stride + 1));
  for (int y = 0; y < height; ++y) {
    raw[static_cast<size_t>(y) * static_cast<size_t>(stride + 1)] = 0;
    std::memcpy(raw.data() + static_cast<size_t>(y) * static_cast<size_t>(stride + 1) + 1,
                rgba + static_cast<size_t>(y) * static_cast<size_t>(stride),
                static_cast<size_t>(stride));
  }

  uLongf bound = compressBound(static_cast<uLong>(raw.size()));
  std::vector<uint8_t> compressed(bound);
  uLongf dest_len = bound;
  const int zerr = compress2(compressed.data(), &dest_len, raw.data(), static_cast<uLong>(raw.size()),
                             Z_DEFAULT_COMPRESSION);
  if (zerr != Z_OK) {
    if (error) *error = "zlib compress failed";
    return false;
  }

  std::vector<uint8_t> png;
  png.insert(png.end(), kPngSig, kPngSig + 8);
  uint8_t ihdr[13];
  ihdr[0] = static_cast<uint8_t>((width >> 24) & 0xff);
  ihdr[1] = static_cast<uint8_t>((width >> 16) & 0xff);
  ihdr[2] = static_cast<uint8_t>((width >> 8) & 0xff);
  ihdr[3] = static_cast<uint8_t>(width & 0xff);
  ihdr[4] = static_cast<uint8_t>((height >> 24) & 0xff);
  ihdr[5] = static_cast<uint8_t>((height >> 16) & 0xff);
  ihdr[6] = static_cast<uint8_t>((height >> 8) & 0xff);
  ihdr[7] = static_cast<uint8_t>(height & 0xff);
  ihdr[8] = 8;  // bit depth
  ihdr[9] = 6;  // RGBA
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;
  append_chunk(png, "IHDR", ihdr, 13);
  append_chunk(png, "IDAT", compressed.data(), static_cast<uint32_t>(dest_len));
  append_chunk(png, "IEND", nullptr, 0);

  FILE* fp = std::fopen(path.c_str(), "wb");
  if (!fp) {
    if (error) *error = "failed to open png path";
    return false;
  }
  const size_t nw = std::fwrite(png.data(), 1, png.size(), fp);
  std::fclose(fp);
  if (nw != png.size()) {
    if (error) *error = "short png write";
    return false;
  }
  return true;
}

bool png_ihdr_size(const std::string& path, int* width, int* height) {
  FILE* fp = std::fopen(path.c_str(), "rb");
  if (!fp) return false;
  uint8_t buf[24] = {};
  const size_t n = std::fread(buf, 1, 24, fp);
  std::fclose(fp);
  if (n < 24) return false;
  if (buf[0] != 0x89 || buf[1] != 'P' || buf[2] != 'N' || buf[3] != 'G') return false;
  const int w = (static_cast<int>(buf[16]) << 24) | (static_cast<int>(buf[17]) << 16) |
                (static_cast<int>(buf[18]) << 8) | static_cast<int>(buf[19]);
  const int h = (static_cast<int>(buf[20]) << 24) | (static_cast<int>(buf[21]) << 16) |
                (static_cast<int>(buf[22]) << 8) | static_cast<int>(buf[23]);
  if (w <= 0 || h <= 0) return false;
  if (width) *width = w;
  if (height) *height = h;
  return true;
}

bool wait_for_stable_file(const std::string& path, int timeout_ms, int interval_ms) {
  if (path.empty() || timeout_ms < 0) return false;
  const int step = std::max(1, interval_ms);
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
  std::uintmax_t last_size = static_cast<std::uintmax_t>(-1);
  while (std::chrono::steady_clock::now() < deadline) {
    std::error_code ec;
    const bool exists = std::filesystem::exists(path, ec);
    std::uintmax_t size = 0;
    if (exists && !ec) {
      size = std::filesystem::file_size(path, ec);
      if (ec) size = 0;
    }
    if (size > 0 && size == last_size) return true;
    last_size = size;
    std::this_thread::sleep_for(std::chrono::milliseconds(step));
  }
  std::error_code ec;
  if (!std::filesystem::exists(path, ec)) return false;
  const std::uintmax_t size = std::filesystem::file_size(path, ec);
  return !ec && size > 0;
}

bool make_screenshot_temp_dir(std::string* dir, std::string* error) {
  if (!dir) {
    if (error) *error = "missing screenshot temp dir";
    return false;
  }
  std::filesystem::path parent;
  if (const char* runtime = std::getenv("XDG_RUNTIME_DIR")) {
    parent = std::filesystem::path(runtime) / "steam-frame-mcp";
  } else {
    parent = "/tmp";
  }
  std::error_code ec;
  std::filesystem::create_directories(parent, ec);
  std::string tmpl = (parent / "steam-frame-mcp-ss-XXXXXX").string();
  std::vector<char> buf(tmpl.begin(), tmpl.end());
  buf.push_back('\0');
  if (!mkdtemp(buf.data())) {
    if (error) *error = "mkdtemp failed";
    return false;
  }
  *dir = buf.data();
  return true;
}

bool install_screenshot_png(const std::string& preview_png, const std::string& dest,
                            std::string* error) {
  if (preview_png.empty() || dest.empty()) {
    if (error) *error = "invalid screenshot path";
    return false;
  }
  std::error_code ec;
  std::filesystem::path out(dest);
  if (out.has_parent_path()) {
    std::filesystem::create_directories(out.parent_path(), ec);
  }
  if (std::filesystem::equivalent(preview_png, dest, ec)) return true;
  ec.clear();
  std::filesystem::rename(preview_png, dest, ec);
  if (!ec) return true;
  ec.clear();
  std::filesystem::copy_file(preview_png, dest, std::filesystem::copy_options::overwrite_existing, ec);
  if (ec) {
    if (error) *error = "failed to install preview png";
    return false;
  }
  std::filesystem::remove(preview_png, ec);
  return true;
}

void schedule_screenshot_cleanup(const std::string& dir, const std::string& preview_png,
                                 const std::string& stereo_png, int timeout_ms) {
  std::thread([dir, preview_png, stereo_png, timeout_ms]() {
    if (!stereo_png.empty()) {
      wait_for_stable_file(stereo_png, timeout_ms, kVrScreenshotPollMs);
    }
    std::error_code ec;
    if (!preview_png.empty()) std::filesystem::remove(preview_png, ec);
    if (!stereo_png.empty()) std::filesystem::remove(stereo_png, ec);
    if (!dir.empty()) std::filesystem::remove_all(dir, ec);
  }).detach();
}

bool settle_vr_screenshot(const std::string& preview_base, const std::string& vr_base,
                          const std::string& dir, const std::string& output_path, int* width,
                          int* height, std::string* error, bool defer_cleanup, bool keep_stereo,
                          std::string* stereo_out) {
  const std::string preview_png = preview_base + ".png";
  const std::string stereo_png = vr_base.empty() ? std::string() : vr_base + ".png";
  auto cleanup = [&]() {
    if (defer_cleanup && !keep_stereo) {
      schedule_screenshot_cleanup(dir, preview_png, stereo_png);
    } else {
      if (!keep_stereo) {
        wait_for_stable_file(stereo_png, kVrScreenshotWaitMs, kVrScreenshotPollMs);
      }
      std::error_code ec;
      std::filesystem::remove(preview_png, ec);
      std::filesystem::remove(stereo_png, ec);
      std::filesystem::remove_all(dir, ec);
    }
  };
  if (output_path.empty()) {
    if (error) *error = "missing screenshot output path";
    cleanup();
    return false;
  }
  if (!wait_for_stable_file(preview_png, kVrScreenshotWaitMs, kVrScreenshotPollMs)) {
    if (error) *error = "preview png not ready";
    cleanup();
    return false;
  }
  if (!install_screenshot_png(preview_png, output_path, error)) {
    cleanup();
    return false;
  }
  int w = 0;
  int h = 0;
  if (!png_ihdr_size(output_path, &w, &h)) {
    if (error) *error = "invalid preview png";
    cleanup();
    return false;
  }
  if (width) *width = w;
  if (height) *height = h;
  if (keep_stereo && !stereo_png.empty()) {
    if (wait_for_stable_file(stereo_png, kVrScreenshotWaitMs, kVrScreenshotPollMs)) {
      const std::string dest = stereo_sidecar_path(output_path);
      std::string copy_err;
      if (install_screenshot_png(stereo_png, dest, &copy_err)) {
        if (stereo_out) *stereo_out = dest;
      }
    }
  }
  cleanup();
  return true;
}

}  // namespace sf
