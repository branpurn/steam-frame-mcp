#pragma once

#include "sf_raster.hpp"

#include <string>

namespace sf {

bool type_init();
bool type_available();
std::string loaded_bold_font_path();
std::string loaded_regular_font_path();
std::string loaded_cursor_path();
void log_ui_assets();

int type_text_width(const std::string& text, int pixel_size, bool bold);
int type_line_height(int pixel_size, bool bold);
void type_draw_text(Canvas& canvas, int x, int y, const std::string& text, Color color,
                    int pixel_size, bool bold);

}  // namespace sf
