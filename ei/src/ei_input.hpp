#pragma once

#include <string>

namespace sf {

struct EiRequest {
  std::string action;  // move, move_abs, click, scroll, key, type_text
  double dx = 0;
  double dy = 0;
  double x = 0;
  double y = 0;
  int button = 1;  // 1 left, 2 middle, 3 right
  int scroll_x = 0;
  int scroll_y = 0;
  std::string key;
  std::string text;
  bool dry_run = false;
  bool allow_uinput = true;
  std::string socket_path;
};

struct EiResult {
  bool ok = false;
  std::string backend;  // libei, uinput, dry-run, mock
  std::string message;
  bool connected = false;
  bool disconnected = true;
};

EiResult perform_ei_action(const EiRequest& req);
std::string default_ei_socket_path();
int linux_key_code(const std::string& name);
int linux_button_code(int button);

}  // namespace sf
