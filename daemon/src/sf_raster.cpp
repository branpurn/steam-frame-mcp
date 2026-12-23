#include "sf_raster.hpp"

#include "sf_font.hpp"
#include "sf_math.hpp"

#include <algorithm>
#include <cmath>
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

OverlayTexture render_cursor_orb(int size) {
  Canvas c(size, size);
  c.clear({0, 0, 0, 0});
  const int cx = size / 2;
  const int cy = size / 2;
  const int r = size / 2 - 3;
  const Color cyan{56, 189, 248, 255};
  const Color white{255, 255, 255, 255};
  for (int y = 0; y < size; ++y) {
    for (int x = 0; x < size; ++x) {
      const float dx = static_cast<float>(x - cx);
      const float dy = static_cast<float>(y - cy);
      const float d = std::sqrt(dx * dx + dy * dy);
      if (d < r + 2) {
        const float t = clampf(1.f - d / (r + 2), 0.f, 1.f);
        Color glow{56, 189, 248, static_cast<uint8_t>(210 * t)};
        c.blend_pixel(x, y, glow);
      }
    }
  }
  c.fill_circle(cx, cy, r - 8, {8, 24, 48, 245});
  c.stroke_circle(cx, cy, r - 4, 6, cyan);
  c.stroke_circle(cx, cy, r / 3, 4, white);
  c.fill_circle(cx, cy, 8, white);
  const Color tick{186, 230, 253, 255};
  c.draw_line(cx, cy - r + 4, cx, cy - r / 2, tick);
  c.draw_line(cx, cy + r - 4, cx, cy + r / 2, tick);
  c.draw_line(cx - r + 4, cy, cx - r / 2, cy, tick);
  c.draw_line(cx + r - 4, cy, cx + r / 2, cy, tick);
  return c.texture();
}

OverlayTexture render_callout(const std::string& title, const std::string& body,
                              const std::string& badge, Color accent) {
  const int w = 640;
  const int h = 360;
  Canvas c(w, h);
  c.clear({0, 0, 0, 0});
  const Color card{15, 23, 42, 235};
  const Color white{255, 255, 255, 255};
  const Color cyan{56, 189, 248, 255};
  (void)accent;
  c.fill_round_rect(16, 16, w - 32, h - 72, 18, card);
  c.fill_round_rect(16, 16, w - 32, 8, 4, cyan);
  c.fill_round_rect(16, 16, 12, h - 72, 6, cyan);
  if (!badge.empty()) {
    const int bw = std::min(220, c.text_width(badge, 2) + 20);
    c.fill_round_rect(40, 32, bw, 28, 8, cyan);
    c.draw_text(50, 38, badge, {8, 16, 32, 255}, 2);
  }
  const std::string heading = title.empty() ? "Callout" : title;
  const int title_scale = c.text_width(heading, 4) < (w - 80) ? 4 : 3;
  c.draw_text(40, 72, heading, white, title_scale);
  c.draw_text(41, 72, heading, white, title_scale);
  // Wrap body
  std::string line;
  int y = 120;
  const int max_chars = 32;
  auto flush = [&]() {
    if (!line.empty() && y < h - 100) {
      c.draw_text(40, y, line, white, 3);
      y += 28;
      line.clear();
    }
  };
  std::string word;
  auto push_word = [&]() {
    if (word.empty()) return;
    if (static_cast<int>(line.size() + word.size() + 1) > max_chars) flush();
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
  // Directional pointer / arrow at the bottom
  const int ax = w / 2;
  for (int i = 0; i < 36; ++i) {
    const int half = 18 - i / 2;
    c.draw_line(ax - half, h - 52 + i, ax + half, h - 52 + i, cyan);
  }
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
