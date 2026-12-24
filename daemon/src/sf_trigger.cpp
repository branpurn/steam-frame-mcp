#include "sf_trigger.hpp"

#include "sf_math.hpp"
#include "sf_physics.hpp"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <sys/wait.h>
#include <unistd.h>

namespace sf {
namespace {

bool env_truthy(const char* name, bool fallback) {
  const char* env = std::getenv(name);
  if (!env || !*env) return fallback;
  if (env[0] == '0' && env[1] == '\0') return false;
  if (std::strcmp(env, "false") == 0 || std::strcmp(env, "FALSE") == 0 ||
      std::strcmp(env, "off") == 0 || std::strcmp(env, "OFF") == 0 ||
      std::strcmp(env, "no") == 0 || std::strcmp(env, "NO") == 0) {
    return false;
  }
  return true;
}

float env_float(const char* name, float fallback, float lo, float hi) {
  const char* env = std::getenv(name);
  if (!env || !*env) return fallback;
  char* end = nullptr;
  const float v = std::strtof(env, &end);
  if (end == env) return fallback;
  return clampf(v, lo, hi);
}

const ControllerSample* find_role(const std::vector<ControllerSample>& controllers,
                                  const char* role) {
  for (const auto& c : controllers) {
    if (c.role == role) return &c;
  }
  return nullptr;
}

bool grip_down(const ControllerSample* c) { return c && c->connected && c->grip; }

bool trigger_down(const ControllerSample* c) {
  return c && c->connected && (c->trigger || c->trigger_value >= kGrabTrigger);
}

Json vec_json(Vec3 v) {
  Json o = Json::object();
  o.set("x", Json(v.x));
  o.set("y", Json(v.y));
  o.set("z", Json(v.z));
  return o;
}

Json pose_json(const PoseSample& p) {
  Json o = Json::object();
  o.set("valid", Json(p.valid));
  o.set("position", vec_json(p.position));
  Json q = Json::object();
  q.set("w", Json(p.orientation.w));
  q.set("x", Json(p.orientation.x));
  q.set("y", Json(p.orientation.y));
  q.set("z", Json(p.orientation.z));
  o.set("orientation", std::move(q));
  return o;
}

int64_t now_ms() {
  return std::chrono::duration_cast<std::chrono::milliseconds>(
             std::chrono::system_clock::now().time_since_epoch())
      .count();
}

}  // namespace

HeadsetTrigger::HeadsetTrigger() { load_from_env(); }

HeadsetTrigger::~HeadsetTrigger() { shutdown(); }

void HeadsetTrigger::load_from_env() {
  prefs_.enabled = env_truthy("SF_PTT_ENABLED", true);
  TriggerChord chord = TriggerChord::BothGrips;
  const char* chord_env = std::getenv("SF_PTT_CHORD");
  if (chord_env && *chord_env) parse_chord(chord_env, &chord);
  prefs_.chord = chord;
  prefs_.hold_s = env_float("SF_PTT_HOLD_S", kPttHoldS, 0.05f, 5.f);
  prefs_.max_s = env_float("SF_PTT_MAX_S", kPttMaxS, 0.05f, 120.f);
  const char* hook = std::getenv("STEAM_FRAME_MCP_TRIGGER_WEBHOOK_URL");
  if (hook && *hook && webhook_url_ok(hook)) prefs_.webhook_url = hook;
}

const char* HeadsetTrigger::state_name() const {
  switch (state_) {
    case TriggerState::Arming:
      return "arming";
    case TriggerState::Listening:
      return "listening";
    case TriggerState::Idle:
    default:
      return "idle";
  }
}

const char* HeadsetTrigger::chord_name(TriggerChord chord) {
  switch (chord) {
    case TriggerChord::LeftGripTrigger:
      return "left_grip_trigger";
    case TriggerChord::RightGripTrigger:
      return "right_grip_trigger";
    case TriggerChord::BothGrips:
    default:
      return "both_grips";
  }
}

bool HeadsetTrigger::parse_chord(const std::string& name, TriggerChord* out) {
  if (name == "both_grips") {
    if (out) *out = TriggerChord::BothGrips;
    return true;
  }
  if (name == "left_grip_trigger") {
    if (out) *out = TriggerChord::LeftGripTrigger;
    return true;
  }
  if (name == "right_grip_trigger") {
    if (out) *out = TriggerChord::RightGripTrigger;
    return true;
  }
  return false;
}

bool HeadsetTrigger::webhook_url_ok(const std::string& url) {
  if (url.empty()) return true;
  return url.rfind("http://", 0) == 0 || url.rfind("https://", 0) == 0;
}

int HeadsetTrigger::pending_count() const {
  int n = 0;
  for (const auto& ev : events_) {
    if (!ev.acknowledged) ++n;
  }
  return n;
}

Json HeadsetTrigger::preferences_json() const {
  Json o = Json::object();
  o.set("enabled", Json(prefs_.enabled));
  o.set("chord", Json(chord_name(prefs_.chord)));
  o.set("hold_s", Json(static_cast<double>(prefs_.hold_s)));
  o.set("max_s", Json(static_cast<double>(prefs_.max_s)));
  o.set("webhook_url", Json(prefs_.webhook_url));
  return o;
}

Json HeadsetTrigger::status_json() const {
  Json o = Json::object();
  o.set("enabled", Json(prefs_.enabled));
  o.set("chord", Json(chord_name(prefs_.chord)));
  o.set("state", Json(state_name()));
  o.set("pending_count", Json(pending_count()));
  return o;
}

Json HeadsetTrigger::event_json(const TriggerEvent& ev) const {
  Json o = Json::object();
  o.set("id", Json(ev.id));
  o.set("timestamp_ms", Json(ev.timestamp_ms));
  o.set("chord", Json(ev.chord));
  o.set("duration_s", Json(static_cast<double>(ev.duration_s)));
  o.set("audio_path", Json(ev.audio_path));
  o.set("hmd_pose", pose_json(ev.hmd_pose));
  Json ray = Json::object();
  ray.set("hand", Json(ev.pointing_hand));
  ray.set("origin", vec_json(ev.pointing_origin));
  ray.set("direction", vec_json(ev.pointing_direction));
  o.set("pointing_ray", std::move(ray));
  o.set("surfaces_count", Json(ev.surfaces_count));
  o.set("acknowledged", Json(ev.acknowledged));
  return o;
}

Json HeadsetTrigger::set_preferences(const Json& params) {
  Json r = Json::object();
  TriggerPrefs next = prefs_;
  if (params.has("enabled")) next.enabled = params.at("enabled").as_bool(next.enabled);
  if (params.has("chord") && params.at("chord").is_string()) {
    TriggerChord chord = next.chord;
    if (!parse_chord(params.at("chord").as_string(), &chord)) {
      r.set("ok", Json(false));
      r.set("error", Json("invalid chord"));
      r.set("preferences", preferences_json());
      return r;
    }
    next.chord = chord;
  }
  if (params.has("hold_s") && params.at("hold_s").is_number()) {
    next.hold_s = clampf(static_cast<float>(params.at("hold_s").as_number(next.hold_s)), 0.05f, 5.f);
  }
  if (params.has("max_s") && params.at("max_s").is_number()) {
    next.max_s = clampf(static_cast<float>(params.at("max_s").as_number(next.max_s)), 0.05f, 120.f);
  }
  if (params.has("webhook_url") && params.at("webhook_url").is_string()) {
    const std::string url = params.at("webhook_url").as_string();
    if (!webhook_url_ok(url)) {
      r.set("ok", Json(false));
      r.set("error", Json("webhook_url must be http:// or https://"));
      r.set("preferences", preferences_json());
      return r;
    }
    next.webhook_url = url;
  }
  prefs_ = next;
  if (!prefs_.enabled && state_ == TriggerState::Listening) {
    TriggerStep dummy;
    finish_listen(&dummy, false);
  }
  if (!prefs_.enabled) {
    state_ = TriggerState::Idle;
    arm_s_ = 0.f;
    wait_for_release_ = false;
  }
  r.set("ok", Json(true));
  r.set("preferences", preferences_json());
  return r;
}

Json HeadsetTrigger::poll(const Json& params) {
  const bool unacked_only = params.at("unacknowledged_only").as_bool(true);
  const bool acknowledge = params.at("acknowledge").as_bool(true);
  int limit = params.at("limit").as_int(10);
  if (limit < 0) limit = 0;
  if (limit > kPttRingMax) limit = kPttRingMax;
  Json list = Json::array();
  int n = 0;
  for (auto& ev : events_) {
    if (n >= limit) break;
    if (unacked_only && ev.acknowledged) continue;
    list.push(event_json(ev));
    if (acknowledge) ev.acknowledged = true;
    ++n;
  }
  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("triggers", std::move(list));
  r.set("preferences", preferences_json());
  return r;
}

bool HeadsetTrigger::chord_held(const std::vector<ControllerSample>& controllers,
                                bool any_grabbed) const {
  if (!prefs_.enabled || any_grabbed) return false;
  const ControllerSample* left = find_role(controllers, "left");
  const ControllerSample* right = find_role(controllers, "right");
  switch (prefs_.chord) {
    case TriggerChord::LeftGripTrigger:
      return grip_down(left) && trigger_down(left);
    case TriggerChord::RightGripTrigger:
      return grip_down(right) && trigger_down(right);
    case TriggerChord::BothGrips:
    default:
      return grip_down(left) && grip_down(right);
  }
}

std::vector<std::string> HeadsetTrigger::chord_hands(
    const std::vector<ControllerSample>& controllers) const {
  std::vector<std::string> hands;
  const ControllerSample* left = find_role(controllers, "left");
  const ControllerSample* right = find_role(controllers, "right");
  auto add = [&](const ControllerSample* c) {
    if (c && c->connected) hands.push_back(c->role);
  };
  switch (prefs_.chord) {
    case TriggerChord::LeftGripTrigger:
      add(left);
      break;
    case TriggerChord::RightGripTrigger:
      add(right);
      break;
    case TriggerChord::BothGrips:
    default:
      add(left);
      add(right);
      break;
  }
  return hands;
}

void HeadsetTrigger::capture_snapshot(const std::vector<ControllerSample>& controllers,
                                      const PoseSample& hmd, int surfaces_count) {
  live_.hmd_pose = hmd;
  live_.surfaces_count = surfaces_count;
  const ControllerSample* left = find_role(controllers, "left");
  const ControllerSample* right = find_role(controllers, "right");
  const ControllerSample* point = nullptr;
  if (right && right->connected) point = right;
  else if (left && left->connected)
    point = left;
  if (point) {
    live_.pointing_hand = point->role;
    live_.pointing_origin = point->origin;
    live_.pointing_direction = point->direction;
  } else {
    live_.pointing_hand.clear();
    live_.pointing_origin = {};
    live_.pointing_direction = {0.f, 0.f, -1.f};
  }
}

void HeadsetTrigger::engage(const std::vector<ControllerSample>& controllers,
                            const PoseSample& hmd, int surfaces_count, bool mock_audio,
                            TriggerStep* out) {
  live_ = TriggerEvent{};
  live_.id = "ptt-" + std::to_string(next_id_++);
  live_.timestamp_ms = static_cast<double>(now_ms());
  live_.chord = chord_name(prefs_.chord);
  live_.audio_path = std::string("/tmp/steam-frame-mcp-ptt-") + live_.id + ".wav";
  live_.acknowledged = false;
  capture_snapshot(controllers, hmd, surfaces_count);
  listen_s_ = 0.f;
  state_ = TriggerState::Listening;
  if (!mock_audio) spawn_recorder(live_.audio_path);
  out->engaged = true;
  out->wake_cursor = true;
  out->haptic_hands = chord_hands(controllers);
  out->haptic_us = kHapticPttEngageUs;
  out->bubble_text = kPttListeningText;
  out->bubble_kind = "thought";
  out->bubble_ttl_s = 20.f;
}

void HeadsetTrigger::finish_listen(TriggerStep* out, bool still_held) {
  stop_recorder();
  live_.duration_s = listen_s_;
  events_.push_back(live_);
  while (static_cast<int>(events_.size()) > kPttRingMax) events_.erase(events_.begin());
  live_ = TriggerEvent{};
  listen_s_ = 0.f;
  arm_s_ = 0.f;
  state_ = TriggerState::Idle;
  wait_for_release_ = still_held;
  if (out) {
    out->released = true;
    out->clear_listening = true;
    out->haptic_us = kHapticPttReleaseUs;
    out->bubble_text = kPttTypingText;
    out->bubble_kind = "typing";
    out->bubble_ttl_s = 15.f;
  }
}

TriggerStep HeadsetTrigger::step(float dt, const std::vector<ControllerSample>& controllers,
                                 const PoseSample& hmd, int surfaces_count, bool any_grabbed,
                                 bool mock_audio) {
  TriggerStep out;
  reap_recorder();
  if (!prefs_.enabled) {
    if (state_ == TriggerState::Listening) finish_listen(&out, false);
    state_ = TriggerState::Idle;
    arm_s_ = 0.f;
    wait_for_release_ = false;
    return out;
  }
  const bool held = chord_held(controllers, any_grabbed);
  if (wait_for_release_) {
    if (!held) wait_for_release_ = false;
    else if (state_ != TriggerState::Listening)
      return out;
  }
  if (state_ == TriggerState::Idle) {
    if (held && !wait_for_release_) {
      state_ = TriggerState::Arming;
      arm_s_ = dt;
      if (arm_s_ >= prefs_.hold_s) {
        engage(controllers, hmd, surfaces_count, mock_audio, &out);
        return out;
      }
    }
  } else if (state_ == TriggerState::Arming) {
    if (!held) {
      state_ = TriggerState::Idle;
      arm_s_ = 0.f;
    } else {
      arm_s_ += dt;
      if (arm_s_ >= prefs_.hold_s) engage(controllers, hmd, surfaces_count, mock_audio, &out);
    }
  } else if (state_ == TriggerState::Listening) {
    listen_s_ += dt;
    if (!held || listen_s_ >= prefs_.max_s) {
      out.haptic_hands = chord_hands(controllers);
      finish_listen(&out, held);
    }
  }
  return out;
}

bool HeadsetTrigger::spawn_recorder(const std::string& path) {
  const pid_t pid = fork();
  if (pid < 0) return false;
  if (pid == 0) {
    const int nullfd = open("/dev/null", O_RDWR);
    if (nullfd >= 0) {
      dup2(nullfd, STDIN_FILENO);
      dup2(nullfd, STDOUT_FILENO);
      dup2(nullfd, STDERR_FILENO);
      if (nullfd > 2) close(nullfd);
    }
    char* args_pw[] = {
        const_cast<char*>("pw-record"),
        const_cast<char*>("--format=s16"),
        const_cast<char*>("--rate=16000"),
        const_cast<char*>("--channels=1"),
        const_cast<char*>(path.c_str()),
        nullptr,
    };
    execvp(args_pw[0], args_pw);
    char* args_pa[] = {
        const_cast<char*>("parecord"),
        const_cast<char*>("--file-format=wav"),
        const_cast<char*>("--rate=16000"),
        const_cast<char*>("--channels=1"),
        const_cast<char*>(path.c_str()),
        nullptr,
    };
    execvp(args_pa[0], args_pa);
    _exit(127);
  }
  record_pid_ = pid;
  return true;
}

void HeadsetTrigger::stop_recorder() {
  if (record_pid_ <= 0) return;
  kill(record_pid_, SIGTERM);
  waitpid(record_pid_, nullptr, WNOHANG);
  reap_recorder();
}

void HeadsetTrigger::reap_recorder() {
  if (record_pid_ <= 0) return;
  int status = 0;
  const pid_t r = waitpid(record_pid_, &status, WNOHANG);
  if (r == record_pid_ || (r < 0 && errno == ECHILD)) record_pid_ = -1;
}

void HeadsetTrigger::shutdown() {
  stop_recorder();
  if (record_pid_ > 0) {
    waitpid(record_pid_, nullptr, WNOHANG);
    record_pid_ = -1;
  }
}

}  // namespace sf
