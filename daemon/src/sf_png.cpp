#include "sf_png.hpp"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <string>
#include <vector>
#include <zlib.h>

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

}  // namespace sf
