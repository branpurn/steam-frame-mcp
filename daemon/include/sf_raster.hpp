#pragma once

#include "sf_vr.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace sf {

struct Color {
  uint8_t r = 255, g = 255, b = 255, a = 255;
};

class Canvas {
 public:
  Canvas(int width, int height);
  int width() const { return width_; }
  int height() const { return height_; }
  OverlayTexture texture() const;
  void clear(Color c);
  void set_pixel(int x, int y, Color c);
  void blend_pixel(int x, int y, Color c);
  void fill_rect(int x, int y, int w, int h, Color c);
  void fill_round_rect(int x, int y, int w, int h, int radius, Color c);
  void fill_circle(int cx, int cy, int radius, Color c);
  void stroke_circle(int cx, int cy, int radius, int thickness, Color c);
  void draw_line(int x0, int y0, int x1, int y1, Color c);
  void draw_text(int x, int y, const std::string& text, Color c, int scale = 2);
  int text_width(const std::string& text, int scale = 2) const;

 private:
  int width_;
  int height_;
  std::vector<uint8_t> rgba_;
};

OverlayTexture render_cursor_orb(int size = 320, const std::string& status = "");
std::string cursor_label();
std::string sanitize_cursor_status(const std::string& status);
std::string format_cursor_label(const std::string& status = "");
OverlayTexture render_callout(const std::string& title, const std::string& body,
                              const std::string& badge, Color accent);
OverlayTexture render_primitive(const std::string& kind, Color color);

}  // namespace sf
