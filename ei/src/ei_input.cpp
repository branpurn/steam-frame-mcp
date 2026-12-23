#include "ei_input.hpp"

#include <cctype>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <map>
#include <poll.h>
#include <string>
#include <sys/ioctl.h>
#include <unistd.h>
#include <vector>

#ifdef SF_HAVE_LIBEI
#include <libei-1.0/libei.h>
#endif

namespace sf {
namespace {

const std::map<std::string, int> kKeys = {
    {"esc", KEY_ESC},         {"escape", KEY_ESC},     {"enter", KEY_ENTER},
    {"return", KEY_ENTER},    {"tab", KEY_TAB},        {"space", KEY_SPACE},
    {"backspace", KEY_BACKSPACE}, {"delete", KEY_DELETE}, {"up", KEY_UP},
    {"down", KEY_DOWN},       {"left", KEY_LEFT},      {"right", KEY_RIGHT},
    {"shift", KEY_LEFTSHIFT}, {"ctrl", KEY_LEFTCTRL},  {"alt", KEY_LEFTALT},
    {"meta", KEY_LEFTMETA},   {"super", KEY_LEFTMETA},
};

int letter_code(char c) {
  switch (std::tolower(static_cast<unsigned char>(c))) {
    case 'a': return KEY_A;
    case 'b': return KEY_B;
    case 'c': return KEY_C;
    case 'd': return KEY_D;
    case 'e': return KEY_E;
    case 'f': return KEY_F;
    case 'g': return KEY_G;
    case 'h': return KEY_H;
    case 'i': return KEY_I;
    case 'j': return KEY_J;
    case 'k': return KEY_K;
    case 'l': return KEY_L;
    case 'm': return KEY_M;
    case 'n': return KEY_N;
    case 'o': return KEY_O;
    case 'p': return KEY_P;
    case 'q': return KEY_Q;
    case 'r': return KEY_R;
    case 's': return KEY_S;
    case 't': return KEY_T;
    case 'u': return KEY_U;
    case 'v': return KEY_V;
    case 'w': return KEY_W;
    case 'x': return KEY_X;
    case 'y': return KEY_Y;
    case 'z': return KEY_Z;
    case '1': return KEY_1;
    case '2': return KEY_2;
    case '3': return KEY_3;
    case '4': return KEY_4;
    case '5': return KEY_5;
    case '6': return KEY_6;
    case '7': return KEY_7;
    case '8': return KEY_8;
    case '9': return KEY_9;
    case '0': return KEY_0;
    case '-': return KEY_MINUS;
    case '=': return KEY_EQUAL;
    case '.': return KEY_DOT;
    case ',': return KEY_COMMA;
    case '/': return KEY_SLASH;
    case ';': return KEY_SEMICOLON;
    case ' ': return KEY_SPACE;
    default: return -1;
  }
}

bool needs_shift(char c) {
  if (c >= 'A' && c <= 'Z') return true;
  const char* shifted = "!@#$%^&*()_+{}|:\"<>?~";
  return std::strchr(shifted, c) != nullptr;
}

char unshifted(char c) {
  if (c >= 'A' && c <= 'Z') return static_cast<char>(c - 'A' + 'a');
  switch (c) {
    case '!': return '1';
    case '@': return '2';
    case '#': return '3';
    case '$': return '4';
    case '%': return '5';
    case '^': return '6';
    case '&': return '7';
    case '*': return '8';
    case '(': return '9';
    case ')': return '0';
    case '_': return '-';
    case '+': return '=';
    default: return c;
  }
}

#ifdef SF_HAVE_LIBEI
struct EiSession {
  ei* ctx = nullptr;
  ei_device* pointer = nullptr;
  ei_device* abs_pointer = nullptr;
  ei_device* button = nullptr;
  ei_device* scroll = nullptr;
  ei_device* keyboard = nullptr;
  uint32_t seq = 1;
};

void bind_seat(ei_seat* seat) {
  ei_seat_bind_capabilities(seat, EI_DEVICE_CAP_POINTER, EI_DEVICE_CAP_POINTER_ABSOLUTE,
                            EI_DEVICE_CAP_BUTTON, EI_DEVICE_CAP_SCROLL, EI_DEVICE_CAP_KEYBOARD,
                            nullptr);
}

bool wait_for_devices(EiSession* s, int timeout_ms) {
  const int64_t start_polls = timeout_ms;
  int waited = 0;
  while (waited <= start_polls) {
    pollfd pfd{ei_get_fd(s->ctx), POLLIN, 0};
    const int pr = poll(&pfd, 1, 20);
    waited += 20;
    if (pr < 0) return false;
    ei_dispatch(s->ctx);
    ei_event* ev = nullptr;
    while ((ev = ei_get_event(s->ctx)) != nullptr) {
      const auto type = ei_event_get_type(ev);
      if (type == EI_EVENT_SEAT_ADDED) {
        ei_seat* seat = ei_event_get_seat(ev);
        const char* name = ei_seat_get_name(seat);
        if (!name || std::strcmp(name, "chair") == 0 || std::strcmp(name, "default") == 0) {
          bind_seat(seat);
        } else {
          bind_seat(seat);
        }
      } else if (type == EI_EVENT_DEVICE_ADDED || type == EI_EVENT_DEVICE_RESUMED) {
        ei_device* dev = ei_event_get_device(ev);
        if (ei_device_has_capability(dev, EI_DEVICE_CAP_POINTER)) s->pointer = dev;
        if (ei_device_has_capability(dev, EI_DEVICE_CAP_POINTER_ABSOLUTE)) s->abs_pointer = dev;
        if (ei_device_has_capability(dev, EI_DEVICE_CAP_BUTTON)) s->button = dev;
        if (ei_device_has_capability(dev, EI_DEVICE_CAP_SCROLL)) s->scroll = dev;
        if (ei_device_has_capability(dev, EI_DEVICE_CAP_KEYBOARD)) s->keyboard = dev;
      } else if (type == EI_EVENT_DISCONNECT) {
        ei_event_unref(ev);
        return false;
      }
      ei_event_unref(ev);
    }
    if (s->pointer || s->abs_pointer || s->keyboard || s->button) {
      // Give a couple more ticks for remaining devices.
      if (waited > 80) return true;
    }
  }
  return s->pointer || s->abs_pointer || s->keyboard || s->button;
}

void emit_frame(ei_device* dev, EiSession* s) {
  if (!dev) return;
  ei_device_frame(dev, ei_now(s->ctx));
}

bool run_libei(const EiRequest& req, EiResult* result) {
  EiSession session;
  session.ctx = ei_new_sender(nullptr);
  if (!session.ctx) {
    result->message = "ei_new_sender failed";
    return false;
  }
  ei_configure_name(session.ctx, "steam-frame-mcp");
  const std::string path = req.socket_path.empty() ? default_ei_socket_path() : req.socket_path;
  if (ei_setup_backend_socket(session.ctx, path.c_str()) < 0) {
    result->message = "unable to connect to EI socket";
    ei_unref(session.ctx);
    return false;
  }
  result->connected = true;
  result->disconnected = false;
  if (!wait_for_devices(&session, 800)) {
    result->message = "timed out waiting for Gamescope Virtual Input devices";
    ei_unref(session.ctx);
    result->disconnected = true;
    result->connected = false;
    return false;
  }

  auto start = [&](ei_device* d) {
    if (d) ei_device_start_emulating(d, session.seq++);
  };
  auto stop = [&](ei_device* d) {
    if (d) ei_device_stop_emulating(d);
  };

  bool ok = true;
  if (req.action == "move") {
    ei_device* d = session.pointer ? session.pointer : session.abs_pointer;
    start(d);
    if (session.pointer) {
      ei_device_pointer_motion(session.pointer, req.dx, req.dy);
      emit_frame(session.pointer, &session);
    }
    stop(d);
  } else if (req.action == "move_abs") {
    ei_device* d = session.abs_pointer ? session.abs_pointer : session.pointer;
    start(d);
    if (session.abs_pointer) {
      ei_device_pointer_motion_absolute(session.abs_pointer, req.x, req.y);
      emit_frame(session.abs_pointer, &session);
    }
    stop(d);
  } else if (req.action == "click") {
    ei_device* d = session.button ? session.button : session.pointer;
    const int code = linux_button_code(req.button);
    start(d);
    if (session.button) {
      ei_device_button_button(session.button, static_cast<uint32_t>(code), true);
      emit_frame(session.button, &session);
      ei_device_button_button(session.button, static_cast<uint32_t>(code), false);
      emit_frame(session.button, &session);
    }
    stop(d);
  } else if (req.action == "scroll") {
    ei_device* d = session.scroll ? session.scroll : session.pointer;
    start(d);
    if (session.scroll) {
      ei_device_scroll_discrete(session.scroll, req.scroll_x * 120, req.scroll_y * 120);
      emit_frame(session.scroll, &session);
    }
    stop(d);
  } else if (req.action == "key") {
    ei_device* d = session.keyboard;
    const int code = linux_key_code(req.key);
    if (!d || code < 0) {
      ok = false;
      result->message = "keyboard device or key unavailable";
    } else {
      start(d);
      ei_device_keyboard_key(d, static_cast<uint32_t>(code), true);
      emit_frame(d, &session);
      ei_device_keyboard_key(d, static_cast<uint32_t>(code), false);
      emit_frame(d, &session);
      stop(d);
    }
  } else if (req.action == "type_text") {
    ei_device* d = session.keyboard;
    if (!d) {
      ok = false;
      result->message = "keyboard device unavailable";
    } else {
      start(d);
      for (char ch : req.text) {
        const bool shift = needs_shift(ch);
        const int code = letter_code(unshifted(ch));
        if (code < 0) continue;
        if (shift) {
          ei_device_keyboard_key(d, KEY_LEFTSHIFT, true);
          emit_frame(d, &session);
        }
        ei_device_keyboard_key(d, static_cast<uint32_t>(code), true);
        emit_frame(d, &session);
        ei_device_keyboard_key(d, static_cast<uint32_t>(code), false);
        emit_frame(d, &session);
        if (shift) {
          ei_device_keyboard_key(d, KEY_LEFTSHIFT, false);
          emit_frame(d, &session);
        }
      }
      stop(d);
    }
  } else {
    ok = false;
    result->message = "unknown action";
  }

  ei_unref(session.ctx);
  result->connected = false;
  result->disconnected = true;
  if (ok && result->message.empty()) result->message = "libei action completed";
  result->backend = "libei";
  result->ok = ok;
  return ok;
}
#endif

void uinput_emit(int fd, int type, int code, int value) {
  input_event ev{};
  ev.type = static_cast<uint16_t>(type);
  ev.code = static_cast<uint16_t>(code);
  ev.value = value;
  if (write(fd, &ev, sizeof(ev)) < 0) {
    // Best-effort fallback path.
  }
}

bool run_uinput(const EiRequest& req, EiResult* result) {
  const int fd = open("/dev/uinput", O_WRONLY | O_NONBLOCK);
  if (fd < 0) {
    result->message = "uinput unavailable";
    return false;
  }
  ioctl(fd, UI_SET_EVBIT, EV_KEY);
  ioctl(fd, UI_SET_EVBIT, EV_REL);
  ioctl(fd, UI_SET_EVBIT, EV_ABS);
  ioctl(fd, UI_SET_KEYBIT, BTN_LEFT);
  ioctl(fd, UI_SET_KEYBIT, BTN_RIGHT);
  ioctl(fd, UI_SET_KEYBIT, BTN_MIDDLE);
  ioctl(fd, UI_SET_RELBIT, REL_X);
  ioctl(fd, UI_SET_RELBIT, REL_Y);
  ioctl(fd, UI_SET_RELBIT, REL_WHEEL);
  ioctl(fd, UI_SET_RELBIT, REL_HWHEEL);
  for (int code = 0; code < 256; ++code) ioctl(fd, UI_SET_KEYBIT, code);

  uinput_setup setup{};
  std::snprintf(setup.name, UINPUT_MAX_NAME_SIZE, "steam-frame-mcp-input");
  setup.id.bustype = BUS_USB;
  setup.id.vendor = 0x1209;
  setup.id.product = 0xF12A;
  ioctl(fd, UI_DEV_SETUP, &setup);
  ioctl(fd, UI_DEV_CREATE);
  usleep(20000);

  auto sync = [&]() { uinput_emit(fd, EV_SYN, SYN_REPORT, 0); };

  if (req.action == "move") {
    uinput_emit(fd, EV_REL, REL_X, static_cast<int>(req.dx));
    uinput_emit(fd, EV_REL, REL_Y, static_cast<int>(req.dy));
    sync();
  } else if (req.action == "click") {
    const int code = linux_button_code(req.button);
    uinput_emit(fd, EV_KEY, code, 1);
    sync();
    uinput_emit(fd, EV_KEY, code, 0);
    sync();
  } else if (req.action == "scroll") {
    uinput_emit(fd, EV_REL, REL_HWHEEL, req.scroll_x);
    uinput_emit(fd, EV_REL, REL_WHEEL, req.scroll_y);
    sync();
  } else if (req.action == "key") {
    const int code = linux_key_code(req.key);
    if (code >= 0) {
      uinput_emit(fd, EV_KEY, code, 1);
      sync();
      uinput_emit(fd, EV_KEY, code, 0);
      sync();
    }
  } else if (req.action == "type_text") {
    for (char ch : req.text) {
      const bool shift = needs_shift(ch);
      const int code = letter_code(unshifted(ch));
      if (code < 0) continue;
      if (shift) uinput_emit(fd, EV_KEY, KEY_LEFTSHIFT, 1);
      uinput_emit(fd, EV_KEY, code, 1);
      sync();
      uinput_emit(fd, EV_KEY, code, 0);
      if (shift) uinput_emit(fd, EV_KEY, KEY_LEFTSHIFT, 0);
      sync();
    }
  }

  ioctl(fd, UI_DEV_DESTROY);
  close(fd);
  result->ok = true;
  result->backend = "uinput";
  result->message = "uinput action completed";
  result->connected = false;
  result->disconnected = true;
  return true;
}

}  // namespace

std::string default_ei_socket_path() {
  if (const char* env = std::getenv("GAMESCOPE_EI_SOCKET")) return env;
  if (const char* runtime = std::getenv("XDG_RUNTIME_DIR")) {
    return std::string(runtime) + "/gamescope-0-ei";
  }
  return "/tmp/gamescope-0-ei";
}

int linux_button_code(int button) {
  if (button == 2) return BTN_MIDDLE;
  if (button == 3) return BTN_RIGHT;
  return BTN_LEFT;
}

int linux_key_code(const std::string& name) {
  if (name.size() == 1) return letter_code(name[0]);
  std::string lower;
  lower.reserve(name.size());
  for (char c : name) lower.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
  auto it = kKeys.find(lower);
  if (it != kKeys.end()) return it->second;
  return -1;
}

EiResult perform_ei_action(const EiRequest& req) {
  EiResult result;
  if (req.dry_run) {
    result.ok = true;
    result.backend = "dry-run";
    result.message = "dry-run: no devices connected";
    result.connected = false;
    result.disconnected = true;
    return result;
  }
#ifdef SF_HAVE_LIBEI
  if (run_libei(req, &result)) return result;
#endif
  if (req.allow_uinput && run_uinput(req, &result)) return result;
  if (result.message.empty()) result.message = "no input backend available";
  result.ok = false;
  result.disconnected = true;
  result.connected = false;
  return result;
}

}  // namespace sf
