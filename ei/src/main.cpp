#include "ei_input.hpp"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

namespace {

void usage(const char* argv0) {
  std::fprintf(stderr,
               "Usage: %s --action move|move_abs|click|scroll|key|type_text [options]\n"
               "  --dx N --dy N --x N --y N --button N --scroll-x N --scroll-y N\n"
               "  --key NAME --text STRING --socket PATH --dry-run --no-uinput\n",
               argv0);
}

}  // namespace

int main(int argc, char** argv) {
  sf::EiRequest req;
  for (int i = 1; i < argc; ++i) {
    const char* a = argv[i];
    auto next = [&]() -> const char* { return (i + 1 < argc) ? argv[++i] : ""; };
    if (std::strcmp(a, "--action") == 0)
      req.action = next();
    else if (std::strcmp(a, "--dx") == 0)
      req.dx = std::atof(next());
    else if (std::strcmp(a, "--dy") == 0)
      req.dy = std::atof(next());
    else if (std::strcmp(a, "--x") == 0)
      req.x = std::atof(next());
    else if (std::strcmp(a, "--y") == 0)
      req.y = std::atof(next());
    else if (std::strcmp(a, "--button") == 0)
      req.button = std::atoi(next());
    else if (std::strcmp(a, "--scroll-x") == 0)
      req.scroll_x = std::atoi(next());
    else if (std::strcmp(a, "--scroll-y") == 0)
      req.scroll_y = std::atoi(next());
    else if (std::strcmp(a, "--key") == 0)
      req.key = next();
    else if (std::strcmp(a, "--text") == 0)
      req.text = next();
    else if (std::strcmp(a, "--socket") == 0)
      req.socket_path = next();
    else if (std::strcmp(a, "--dry-run") == 0)
      req.dry_run = true;
    else if (std::strcmp(a, "--no-uinput") == 0)
      req.allow_uinput = false;
    else if (std::strcmp(a, "--help") == 0) {
      usage(argv[0]);
      return 0;
    } else {
      usage(argv[0]);
      return 2;
    }
  }
  if (req.action.empty()) {
    usage(argv[0]);
    return 2;
  }
  sf::EiResult result = sf::perform_ei_action(req);
  std::printf(
      "{\"ok\":%s,\"backend\":\"%s\",\"message\":\"%s\",\"connected\":%s,\"disconnected\":%s}\n",
      result.ok ? "true" : "false", result.backend.c_str(), result.message.c_str(),
      result.connected ? "true" : "false", result.disconnected ? "true" : "false");
  return result.ok ? 0 : 1;
}
