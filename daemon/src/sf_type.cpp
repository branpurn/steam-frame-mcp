#include "sf_type.hpp"

#include "sf_xcursor.hpp"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <mutex>
#include <vector>

#ifdef SF_HAVE_FREETYPE
#include <ft2build.h>
#include FT_FREETYPE_H
#endif

namespace sf {
namespace {

std::mutex g_mu;
bool g_ready = false;
std::string g_bold_path;
std::string g_regular_path;
std::string g_cursor_path;

#ifdef SF_HAVE_FREETYPE
FT_Library g_library = nullptr;
FT_Face g_bold = nullptr;
FT_Face g_regular = nullptr;
#endif

bool file_readable(const std::string& path) {
  std::ifstream in(path, std::ios::binary);
  return static_cast<bool>(in);
}

void add_home_font(std::vector<std::string>& paths, const char* relative) {
  if (const char* home = std::getenv("HOME")) {
    if (home[0] != '\0') paths.push_back(std::string(home) + relative);
  }
}

std::string first_existing(const std::vector<std::string>& paths) {
  for (const std::string& path : paths) {
    if (file_readable(path)) return path;
  }
  return {};
}

std::vector<std::string> bold_font_candidates() {
  std::vector<std::string> paths;
  if (const char* env = std::getenv("SF_FONT_BOLD")) {
    if (env[0] != '\0') paths.emplace_back(env);
  }
  paths.emplace_back("/usr/share/fonts/noto/NotoSans-Bold.ttf");
  paths.emplace_back("/usr/share/fonts/noto/NotoSans-Medium.ttf");
  add_home_font(paths, "/.local/share/Steam/clientui/fonts/GoNotoKurrent-Bold.ttf");
  paths.emplace_back("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf");
  paths.emplace_back("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf");
  return paths;
}

std::vector<std::string> regular_font_candidates() {
  std::vector<std::string> paths;
  if (const char* env = std::getenv("SF_FONT_REGULAR")) {
    if (env[0] != '\0') paths.emplace_back(env);
  }
  paths.emplace_back("/usr/share/fonts/noto/NotoSans-Regular.ttf");
  add_home_font(paths, "/.local/share/Steam/clientui/fonts/GoNotoKurrent-Regular.ttf");
  paths.emplace_back("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf");
  paths.emplace_back("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf");
  return paths;
}

}  // namespace

bool type_init() {
  std::lock_guard<std::mutex> lock(g_mu);
  if (g_ready) return type_available();
  g_ready = true;
  XcursorImage cursor;
  load_system_cursor(&cursor, &g_cursor_path);
#ifdef SF_HAVE_FREETYPE
  if (FT_Init_FreeType(&g_library) != 0) {
    g_library = nullptr;
    return false;
  }
  g_bold_path = first_existing(bold_font_candidates());
  g_regular_path = first_existing(regular_font_candidates());
  if (!g_bold_path.empty() && FT_New_Face(g_library, g_bold_path.c_str(), 0, &g_bold) != 0) {
    g_bold = nullptr;
    g_bold_path.clear();
  }
  if (!g_regular_path.empty() &&
      FT_New_Face(g_library, g_regular_path.c_str(), 0, &g_regular) != 0) {
    g_regular = nullptr;
    g_regular_path.clear();
  }
  if (!g_regular && g_bold) g_regular = g_bold;
  if (!g_bold && g_regular) g_bold = g_regular;
  return g_bold != nullptr;
#else
  (void)bold_font_candidates;
  (void)regular_font_candidates;
  return false;
#endif
}

bool type_available() {
#ifdef SF_HAVE_FREETYPE
  return g_bold != nullptr || g_regular != nullptr;
#else
  return false;
#endif
}

std::string loaded_bold_font_path() { return g_bold_path; }
std::string loaded_regular_font_path() { return g_regular_path; }
std::string loaded_cursor_path() { return g_cursor_path; }

void log_ui_assets() {
  type_init();
  std::fprintf(stderr, "cursor_file=%s\n",
               g_cursor_path.empty() ? "fallback-pointer" : g_cursor_path.c_str());
  std::fprintf(stderr, "font_bold=%s\n",
               g_bold_path.empty() ? "bitmap-fallback" : g_bold_path.c_str());
  std::fprintf(stderr, "font_regular=%s\n",
               g_regular_path.empty() ? "bitmap-fallback" : g_regular_path.c_str());
}

int type_text_width(const std::string& text, int pixel_size, bool bold) {
  type_init();
  const std::string clean = sanitize_overlay_text(text);
#ifdef SF_HAVE_FREETYPE
  FT_Face face = bold ? g_bold : g_regular;
  if (face && pixel_size > 0) {
    FT_Set_Pixel_Sizes(face, 0, static_cast<FT_UInt>(pixel_size));
    int width = 0;
    for (unsigned char ch : clean) {
      if (FT_Load_Char(face, ch, FT_LOAD_DEFAULT) != 0) continue;
      width += static_cast<int>(face->glyph->advance.x >> 6);
    }
    return width;
  }
#endif
  const int scale = std::max(1, pixel_size / 8);
  return static_cast<int>(clean.size()) * 6 * scale;
}

int type_line_height(int pixel_size, bool bold) {
  type_init();
#ifdef SF_HAVE_FREETYPE
  FT_Face face = bold ? g_bold : g_regular;
  if (face && pixel_size > 0) {
    FT_Set_Pixel_Sizes(face, 0, static_cast<FT_UInt>(pixel_size));
    return static_cast<int>(face->size->metrics.height >> 6);
  }
#endif
  return std::max(8, pixel_size);
}

void type_draw_text(Canvas& canvas, int x, int y, const std::string& text, Color color,
                    int pixel_size, bool bold) {
  type_init();
  const std::string clean = sanitize_overlay_text(text);
#ifdef SF_HAVE_FREETYPE
  FT_Face face = bold ? g_bold : g_regular;
  if (face && pixel_size > 0) {
    FT_Set_Pixel_Sizes(face, 0, static_cast<FT_UInt>(pixel_size));
    const int baseline = y + static_cast<int>(face->size->metrics.ascender >> 6);
    int pen = x;
    for (unsigned char ch : clean) {
      if (FT_Load_Char(face, ch, FT_LOAD_RENDER) != 0) continue;
      const FT_GlyphSlot glyph = face->glyph;
      const FT_Bitmap& bmp = glyph->bitmap;
      for (unsigned row = 0; row < bmp.rows; ++row) {
        for (unsigned col = 0; col < bmp.width; ++col) {
          const uint8_t cover = bmp.buffer[row * bmp.pitch + col];
          if (cover == 0) continue;
          Color pixel = color;
          pixel.a = static_cast<uint8_t>((static_cast<int>(color.a) * cover) / 255);
          canvas.blend_pixel(pen + glyph->bitmap_left + static_cast<int>(col),
                             baseline - glyph->bitmap_top + static_cast<int>(row), pixel);
        }
      }
      pen += static_cast<int>(glyph->advance.x >> 6);
    }
    return;
  }
#endif
  const int scale = std::max(1, pixel_size / 8);
  canvas.draw_text(x, y, clean, color, scale);
}

}  // namespace sf
