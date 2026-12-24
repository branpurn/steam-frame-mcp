#pragma once

#include "sf_math.hpp"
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

constexpr const char* kCursorBubblesOverlayKey = "steam.frame.mcp.cursor_bubbles";
constexpr int kBubbleMaxVisible = 3;
constexpr int kBubbleWrapChars = 36;
constexpr int kBubbleMaxLines = 4;
constexpr int kBubbleCanvasW = 512;
constexpr int kBubbleCanvasH = 640;
constexpr float kBubbleTtlReplyS = 12.f;
constexpr float kBubbleTtlThoughtS = 5.f;
constexpr float kBubbleTtlTypingS = 15.f;
constexpr float kBubbleFadeS = 0.8f;
constexpr float kBubbleOffsetXM = 0.14f;
constexpr float kBubbleOffsetYM = 0.05f;
constexpr float kBubbleFollowHz = 12.f;
constexpr float kBubbleWidthPerMeter = 0.24f;
constexpr float kBubbleWidthMinM = 0.22f;
constexpr float kBubbleWidthMaxM = 0.55f;

inline bool is_bubble_kind(const std::string& kind) {
  return kind == "reply" || kind == "thought" || kind == "typing";
}

inline float bubble_default_ttl_s(const std::string& kind) {
  if (kind == "thought") return kBubbleTtlThoughtS;
  if (kind == "typing") return kBubbleTtlTypingS;
  return kBubbleTtlReplyS;
}

inline float bubble_fade_alpha(float remaining_s, float fade_s = kBubbleFadeS) {
  if (remaining_s <= 0.f) return 0.f;
  if (remaining_s >= fade_s) return 1.f;
  return remaining_s / fade_s;
}

inline float bubble_overlay_width_m(float dist_to_hmd) {
  return clampf(dist_to_hmd * kBubbleWidthPerMeter, kBubbleWidthMinM, kBubbleWidthMaxM);
}

struct BubbleDrawItem {
  std::string text;
  std::string kind;  // reply, thought, typing
  bool newest = false;
  float dim = 1.f;
};

std::vector<std::string> wrap_bubble_text(const std::string& text, int max_chars = kBubbleWrapChars,
                                          int max_lines = kBubbleMaxLines);
OverlayTexture render_cursor_bubbles(const std::vector<BubbleDrawItem>& items,
                                     int width = kBubbleCanvasW, int height = kBubbleCanvasH);

}  // namespace sf
