#include "sf_raster.hpp"

#include "sf_font.hpp"
#include "sf_math.hpp"
#include "sf_type.hpp"
#include "sf_xcursor.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <cstring>

namespace sf {

Canvas::Canvas(int width, int height) : width_(width), height_(height) {
  rgba_.assign(static_cast<size_t>(width * height * 4), 0);
}

OverlayTexture Canvas::texture() const {
  OverlayTexture t;
  t.width = width_;
  t.height = height_;
  t.rgba = rgba_;
  return t;
}

void Canvas::clear(Color c) {
  for (int i = 0; i < width_ * height_; ++i) {
    rgba_[i * 4 + 0] = c.r;
    rgba_[i * 4 + 1] = c.g;
    rgba_[i * 4 + 2] = c.b;
    rgba_[i * 4 + 3] = c.a;
  }
}

void Canvas::set_pixel(int x, int y, Color c) {
  if (x < 0 || y < 0 || x >= width_ || y >= height_) return;
  const int i = (y * width_ + x) * 4;
  rgba_[i + 0] = c.r;
  rgba_[i + 1] = c.g;
  rgba_[i + 2] = c.b;
  rgba_[i + 3] = c.a;
}

void Canvas::blend_pixel(int x, int y, Color c) {
  if (x < 0 || y < 0 || x >= width_ || y >= height_) return;
  const int i = (y * width_ + x) * 4;
  const float src_a = c.a / 255.f;
  const float dst_a = rgba_[i + 3] / 255.f;
  const float out_a = src_a + dst_a * (1.f - src_a);
  if (out_a <= 1e-6f) {
    rgba_[i + 0] = 0;
    rgba_[i + 1] = 0;
    rgba_[i + 2] = 0;
    rgba_[i + 3] = 0;
    return;
  }
  // Straight (non-premultiplied) RGBA for SetOverlayRaw. Premultiplying here would
  // darken overlays a second time in the SteamVR compositor.
  auto mix = [&](uint8_t src, uint8_t dst) {
    const float out = (src * src_a + dst * dst_a * (1.f - src_a)) / out_a;
    return static_cast<uint8_t>(clampf(out, 0.f, 255.f) + 0.5f);
  };
  rgba_[i + 0] = mix(c.r, rgba_[i + 0]);
  rgba_[i + 1] = mix(c.g, rgba_[i + 1]);
  rgba_[i + 2] = mix(c.b, rgba_[i + 2]);
  rgba_[i + 3] = static_cast<uint8_t>(clampf(out_a * 255.f, 0.f, 255.f) + 0.5f);
}

void Canvas::fill_rect(int x, int y, int w, int h, Color c) {
  for (int yy = y; yy < y + h; ++yy) {
    for (int xx = x; xx < x + w; ++xx) {
      blend_pixel(xx, yy, c);
    }
  }
}

void Canvas::fill_round_rect(int x, int y, int w, int h, int radius, Color c) {
  radius = std::max(0, std::min(radius, std::min(w, h) / 2));
  for (int yy = 0; yy < h; ++yy) {
    for (int xx = 0; xx < w; ++xx) {
      const int px = x + xx;
      const int py = y + yy;
      bool inside = true;
      auto corner = [&](int cx, int cy) {
        const int dx = px - cx;
        const int dy = py - cy;
        return dx * dx + dy * dy <= radius * radius;
      };
      if (xx < radius && yy < radius) inside = corner(x + radius, y + radius);
      else if (xx >= w - radius && yy < radius) inside = corner(x + w - radius - 1, y + radius);
      else if (xx < radius && yy >= h - radius) inside = corner(x + radius, y + h - radius - 1);
      else if (xx >= w - radius && yy >= h - radius)
        inside = corner(x + w - radius - 1, y + h - radius - 1);
      if (inside) blend_pixel(px, py, c);
    }
  }
}

void Canvas::fill_circle(int cx, int cy, int radius, Color c) {
  const int r2 = radius * radius;
  for (int y = -radius; y <= radius; ++y) {
    for (int x = -radius; x <= radius; ++x) {
      if (x * x + y * y <= r2) blend_pixel(cx + x, cy + y, c);
    }
  }
}

void Canvas::stroke_circle(int cx, int cy, int radius, int thickness, Color c) {
  const int r_out = radius;
  const int r_in = std::max(0, radius - thickness);
  const int o2 = r_out * r_out;
  const int i2 = r_in * r_in;
  for (int y = -r_out; y <= r_out; ++y) {
    for (int x = -r_out; x <= r_out; ++x) {
      const int d = x * x + y * y;
      if (d <= o2 && d >= i2) blend_pixel(cx + x, cy + y, c);
    }
  }
}

void Canvas::draw_line(int x0, int y0, int x1, int y1, Color c) {
  int dx = std::abs(x1 - x0), sx = x0 < x1 ? 1 : -1;
  int dy = -std::abs(y1 - y0), sy = y0 < y1 ? 1 : -1;
  int err = dx + dy;
  while (true) {
    blend_pixel(x0, y0, c);
    if (x0 == x1 && y0 == y1) break;
    const int e2 = 2 * err;
    if (e2 >= dy) {
      err += dy;
      x0 += sx;
    }
    if (e2 <= dx) {
      err += dx;
      y0 += sy;
    }
  }
}

int Canvas::text_width(const std::string& text, int scale) const {
  return static_cast<int>(text.size()) * 6 * scale;
}

void Canvas::draw_text(int x, int y, const std::string& text, Color c, int scale) {
  int cx = x;
  for (unsigned char ch : text) {
    if (ch < 32 || ch > 126) ch = '?';
    const uint8_t* glyph = kFont5x7[ch - 32];
    for (int row = 0; row < 7; ++row) {
      for (int col = 0; col < 5; ++col) {
        if (glyph[row] & (1 << (4 - col))) {
          fill_rect(cx + col * scale, y + row * scale, scale, scale, c);
        }
      }
    }
    cx += 6 * scale;
  }
}

std::string cursor_label() {
  if (const char* env = std::getenv("SF_CURSOR_LABEL")) {
    return env;
  }
  return "Grok";
}

std::string sanitize_cursor_status(const std::string& status) {
  std::string out;
  for (unsigned char c : status) {
    if (out.size() >= 16) break;
    if (std::isalnum(c) || c == ' ' || c == '-' || c == '_') {
      out.push_back(static_cast<char>(c));
    }
  }
  while (!out.empty() && out.front() == ' ') out.erase(out.begin());
  while (!out.empty() && out.back() == ' ') out.pop_back();
  return out;
}

std::string format_cursor_label(const std::string& status) {
  const std::string base = cursor_label();
  if (base.empty()) return {};
  const std::string clean = sanitize_cursor_status(status);
  if (clean.empty()) return base;
  return base + " · " + clean;
}

namespace {

void blit_bilinear(Canvas& canvas, const OverlayTexture& src, int dst_x, int dst_y, int dst_w,
                   int dst_h) {
  if (src.width <= 0 || src.height <= 0 || dst_w <= 0 || dst_h <= 0) return;
  for (int y = 0; y < dst_h; ++y) {
    const float v = (static_cast<float>(y) + 0.5f) * static_cast<float>(src.height) /
                        static_cast<float>(dst_h) -
                    0.5f;
    const int y0 = std::max(0, std::min(src.height - 1, static_cast<int>(std::floor(v))));
    const int y1 = std::min(src.height - 1, y0 + 1);
    const float fy = clampf(v - static_cast<float>(y0), 0.f, 1.f);
    for (int x = 0; x < dst_w; ++x) {
      const float u = (static_cast<float>(x) + 0.5f) * static_cast<float>(src.width) /
                          static_cast<float>(dst_w) -
                      0.5f;
      const int x0 = std::max(0, std::min(src.width - 1, static_cast<int>(std::floor(u))));
      const int x1 = std::min(src.width - 1, x0 + 1);
      const float fx = clampf(u - static_cast<float>(x0), 0.f, 1.f);
      auto sample = [&](int sx, int sy, int channel) {
        return static_cast<float>(src.rgba[(sy * src.width + sx) * 4 + channel]);
      };
      Color c;
      for (int ch = 0; ch < 4; ++ch) {
        const float top = sample(x0, y0, ch) * (1.f - fx) + sample(x1, y0, ch) * fx;
        const float bot = sample(x0, y1, ch) * (1.f - fx) + sample(x1, y1, ch) * fx;
        const float value = top * (1.f - fy) + bot * fy;
        const uint8_t packed = static_cast<uint8_t>(clampf(value, 0.f, 255.f) + 0.5f);
        if (ch == 0) c.r = packed;
        if (ch == 1) c.g = packed;
        if (ch == 2) c.b = packed;
        if (ch == 3) c.a = packed;
      }
      if (c.a > 0) canvas.blend_pixel(dst_x + x, dst_y + y, c);
    }
  }
}

bool point_in_poly(float x, float y, const float* pts, int n) {
  bool inside = false;
  for (int i = 0, j = n - 1; i < n; j = i++) {
    const float xi = pts[i * 2], yi = pts[i * 2 + 1];
    const float xj = pts[j * 2], yj = pts[j * 2 + 1];
    const bool intersect = ((yi > y) != (yj > y)) &&
                           (x < (xj - xi) * (y - yi) / ((yj - yi) + 1e-6f) + xi);
    if (intersect) inside = !inside;
  }
  return inside;
}

OverlayTexture fallback_breeze_pointer(int size) {
  Canvas c(size, size);
  c.clear({0, 0, 0, 0});
  const float s = static_cast<float>(size);
  // Classic left_ptr silhouette: tip at upper left, tail toward lower right.
  const float poly[] = {
      0.10f * s, 0.08f * s, 0.10f * s, 0.70f * s, 0.28f * s, 0.54f * s, 0.40f * s, 0.86f * s,
      0.52f * s, 0.80f * s, 0.38f * s, 0.48f * s, 0.62f * s, 0.48f * s,
  };
  const int n = 7;
  const Color fill{28, 30, 36, 245};
  const Color outline{255, 255, 255, 255};
  const int stroke = std::max(2, size / 28);
  for (int y = 0; y < size; ++y) {
    for (int x = 0; x < size; ++x) {
      const float px = static_cast<float>(x) + 0.5f;
      const float py = static_cast<float>(y) + 0.5f;
      if (point_in_poly(px, py, poly, n)) {
        c.set_pixel(x, y, fill);
        continue;
      }
      bool near = false;
      for (int oy = -stroke; oy <= stroke && !near; ++oy) {
        for (int ox = -stroke; ox <= stroke; ++ox) {
          if (ox * ox + oy * oy > stroke * stroke) continue;
          if (point_in_poly(px + static_cast<float>(ox), py + static_cast<float>(oy), poly, n)) {
            near = true;
            break;
          }
        }
      }
      if (near) c.set_pixel(x, y, outline);
    }
  }
  return c.texture();
}

}  // namespace

OverlayTexture render_cursor_orb(int size, const std::string& status) {
  if (size < 32) size = 32;
  type_init();
  Canvas canvas(size, size);
  canvas.clear({0, 0, 0, 0});

  OverlayTexture pointer;
  XcursorImage loaded;
  if (load_system_cursor(&loaded, nullptr)) {
    pointer = std::move(loaded.texture);
  } else {
    pointer = fallback_breeze_pointer(std::max(64, size * 3 / 4));
  }

  const std::string label = format_cursor_label(status);
  int text_px = size >= 280 ? 32 : (size >= 160 ? 20 : 13);
  const int max_pill_w = size - 16;
  const int pad_x = std::max(8, size / 28);
  const int pad_y = std::max(5, size / 48);
  if (!label.empty()) {
    while (text_px > 11 && type_text_width(label, text_px, true) + pad_x * 2 > max_pill_w) {
      text_px -= 1;
    }
  }
  const int label_band = label.empty() ? 0 : std::max(24, type_line_height(text_px, true) + pad_y * 2 + 10);
  const int avail_h = std::max(8, size - label_band - 8);
  const int avail_w = size - 12;
  float scale = std::min(static_cast<float>(avail_w) / static_cast<float>(std::max(1, pointer.width)),
                         static_cast<float>(avail_h) / static_cast<float>(std::max(1, pointer.height)));
  if (pointer.width == size * 4 / 5 && pointer.height <= avail_h) {
    scale = 1.f;
  }
  const int dst_w = std::max(1, static_cast<int>(pointer.width * scale + 0.5f));
  const int dst_h = std::max(1, static_cast<int>(pointer.height * scale + 0.5f));
  const int dst_x = std::max(4, (size - dst_w) / 2 - size / 16);
  const int dst_y = 6;
  blit_bilinear(canvas, pointer, dst_x, dst_y, dst_w, dst_h);

  if (!label.empty()) {
    const int tw = type_text_width(label, text_px, true);
    const int th = type_line_height(text_px, true);
    const int pill_w = std::min(max_pill_w, tw + pad_x * 2);
    const int pill_h = th + pad_y * 2;
    const int pill_x = (size - pill_w) / 2;
    const int pill_y = size - pill_h - 8;
    canvas.fill_round_rect(pill_x - 1, pill_y - 1, pill_w + 2, pill_h + 2, pill_h / 2 + 1,
                           {84, 105, 130, 255});
    canvas.fill_round_rect(pill_x, pill_y, pill_w, pill_h, pill_h / 2, {23, 29, 37, 235});
    type_draw_text(canvas, pill_x + pad_x, pill_y + pad_y, label, {242, 245, 249, 255}, text_px,
                   true);
  }
  return canvas.texture();
}

namespace {

float sd_round_rect(float px, float py, float x, float y, float w, float h, float r) {
  const float cx = std::fabs(px - (x + w * 0.5f)) - (w * 0.5f - r);
  const float cy = std::fabs(py - (y + h * 0.5f)) - (h * 0.5f - r);
  const float ox = std::max(cx, 0.f);
  const float oy = std::max(cy, 0.f);
  return std::sqrt(ox * ox + oy * oy) + std::min(std::max(cx, cy), 0.f) - r;
}

Color lerp_color(Color a, Color b, float t) {
  t = clampf(t, 0.f, 1.f);
  Color o;
  o.r = static_cast<uint8_t>(a.r + (b.r - a.r) * t);
  o.g = static_cast<uint8_t>(a.g + (b.g - a.g) * t);
  o.b = static_cast<uint8_t>(a.b + (b.b - a.b) * t);
  o.a = static_cast<uint8_t>(a.a + (b.a - a.a) * t);
  return o;
}

}  // namespace

OverlayTexture render_callout(const std::string& title, const std::string& body,
                              const std::string& badge, Color accent) {
  (void)accent;
  type_init();
  const int w = 960;
  const int h = 540;
  Canvas c(w, h);
  c.clear({0, 0, 0, 0});
  const float card_x = 18.f;
  const float card_y = 18.f;
  const float card_w = static_cast<float>(w) - 36.f;
  const float card_h = static_cast<float>(h) - 36.f;
  const float radius = 24.f;
  const Color top{27, 35, 46, 238};
  const Color bottom{19, 25, 33, 238};
  const Color border{67, 86, 107, 255};
  const Color accent_line{102, 192, 244, 255};
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const float d = sd_round_rect(static_cast<float>(x) + 0.5f, static_cast<float>(y) + 0.5f,
                                    card_x, card_y, card_w, card_h, radius);
      if (d > 1.6f) continue;
      const float t = (static_cast<float>(y) - card_y) / card_h;
      Color fill = lerp_color(top, bottom, t);
      if (d > -2.0f) {
        const float edge = clampf(1.6f - d, 0.f, 1.f);
        fill = lerp_color(fill, border, edge);
        fill.a = static_cast<uint8_t>(fill.a * clampf(1.6f - std::max(d, 0.f), 0.f, 1.f));
      } else {
        fill.a = static_cast<uint8_t>(fill.a * clampf(1.f - d - 0.2f, 0.f, 1.f) > 0.99f
                                          ? fill.a
                                          : fill.a);
      }
      if (d < 0.f) c.set_pixel(x, y, fill);
      else if (d < 1.6f) {
        fill.a = static_cast<uint8_t>(border.a * clampf(1.6f - d, 0.f, 1.f));
        c.blend_pixel(x, y, fill);
      }
    }
  }
  c.fill_rect(48, 40, w - 96, 2, accent_line);
  int y = 56;
  if (!badge.empty()) {
    type_draw_text(c, 52, y, badge, {102, 192, 244, 255}, 22, true);
    y += 34;
  }
  const std::string heading = title.empty() ? "Callout" : title;
  type_draw_text(c, 52, y, heading, {243, 246, 250, 255}, 38, true);
  y += 52;
  c.fill_rect(52, y, w - 104, 1, {46, 60, 77, 255});
  y += 22;
  const int body_px = 28;
  const int line_h = std::max(36, type_line_height(body_px, false) + 8);
  const int max_w = w - 104;
  std::string line;
  auto flush = [&]() {
    if (!line.empty() && y + line_h < h - 40) {
      type_draw_text(c, 52, y, line, {200, 211, 223, 255}, body_px, false);
      y += line_h;
      line.clear();
    }
  };
  std::string word;
  auto push_word = [&]() {
    if (word.empty()) return;
    const std::string trial = line.empty() ? word : line + " " + word;
    if (!line.empty() && type_text_width(trial, body_px, false) > max_w) flush();
    if (!line.empty()) line.push_back(' ');
    line += word;
    word.clear();
  };
  for (char ch : body) {
    if (ch == '\n') {
      push_word();
      flush();
    } else if (ch == ' ') {
      push_word();
    } else {
      word.push_back(ch);
    }
  }
  push_word();
  flush();
  return c.texture();
}

OverlayTexture render_primitive(const std::string& kind, Color color) {
  const int s = 384;
  Canvas c(s, s);
  c.clear({0, 0, 0, 0});
  const int cx = s / 2;
  const int cy = s / 2;
  Color fill = color;
  fill.a = 230;
  Color edge = color;
  edge.a = 255;
  const Color cyan{56, 189, 248, 255};
  const Color violet{167, 139, 250, 255};

  auto shade_poly_line = [&](int x0, int y0, int x1, int y1) { c.draw_line(x0, y0, x1, y1, edge); };

  if (kind == "sphere") {
    c.fill_circle(cx, cy, 120, fill);
    c.stroke_circle(cx, cy, 120, 4, edge);
    c.stroke_circle(cx, cy, 70, 2, edge);
    for (int i = -2; i <= 2; ++i) {
      c.stroke_circle(cx, cy + i * 18, 120 - std::abs(i) * 16, 1, edge);
    }
  } else if (kind == "pyramid") {
    const int topx = cx, topy = cy - 120;
    const int blx = cx - 120, bly = cy + 90;
    const int brx = cx + 120, bry = cy + 90;
    const int midx = cx + 20, midy = cy + 40;
    shade_poly_line(topx, topy, blx, bly);
    shade_poly_line(topx, topy, brx, bry);
    shade_poly_line(blx, bly, brx, bry);
    shade_poly_line(topx, topy, midx, midy);
    shade_poly_line(blx, bly, midx, midy);
    shade_poly_line(brx, bry, midx, midy);
    c.fill_circle(cx, cy + 20, 8, fill);
  } else if (kind == "ring") {
    c.stroke_circle(cx, cy, 120, 18, edge);
    c.stroke_circle(cx, cy, 78, 3, fill);
    c.stroke_circle(cx, cy - 10, 120, 2, {255, 255, 255, 80});
  } else {
    // cube (default): luminous cyan/violet edges with shaded faces
    const int a = 78;
    const int dx = 54, dy = -44;
    const int x0 = cx - a, y0 = cy - a + 24;
    const int x1 = cx + a, y1 = cy + a + 24;
    Color front{56, 189, 248, 235};
    Color side{109, 80, 220, 235};
    Color top{196, 181, 253, 235};
    c.fill_rect(x0, y0, x1 - x0, y1 - y0, front);
    for (int i = 0; i < dx; ++i) {
      const int yy0 = y0 + (dy * i) / dx;
      const int yy1 = y1 + (dy * i) / dx;
      c.draw_line(x1 + i, yy0, x1 + i, yy1, side);
    }
    for (int i = 0; i < -dy; ++i) {
      const int xx0 = x0 + (dx * i) / (-dy);
      const int xx1 = x1 + (dx * i) / (-dy);
      c.draw_line(xx0, y0 - i, xx1, y0 - i, top);
    }
    shade_poly_line(x0, y0, x1, y0);
    shade_poly_line(x1, y0, x1, y1);
    shade_poly_line(x1, y1, x0, y1);
    shade_poly_line(x0, y1, x0, y0);
    shade_poly_line(x0 + dx, y0 + dy, x1 + dx, y0 + dy);
    shade_poly_line(x1 + dx, y0 + dy, x1 + dx, y1 + dy);
    shade_poly_line(x1 + dx, y1 + dy, x0 + dx, y1 + dy);
    shade_poly_line(x0 + dx, y1 + dy, x0 + dx, y0 + dy);
    shade_poly_line(x0, y0, x0 + dx, y0 + dy);
    shade_poly_line(x1, y0, x1 + dx, y0 + dy);
    shade_poly_line(x1, y1, x1 + dx, y1 + dy);
    shade_poly_line(x0, y1, x0 + dx, y1 + dy);
    auto glow_edge = [&](int ax, int ay, int bx, int by) {
      c.draw_line(ax, ay, bx, by, cyan);
      c.draw_line(ax, ay + 1, bx, by + 1, violet);
    };
    glow_edge(x0, y0, x1, y0);
    glow_edge(x1, y0, x1, y1);
    glow_edge(x1, y1, x0, y1);
    glow_edge(x0, y1, x0, y0);
  }
  return c.texture();
}

}  // namespace sf
