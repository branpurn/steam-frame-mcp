#pragma once

#include "sf_json.hpp"
#include "sf_vr.hpp"

#include <cstdint>
#include <string>
#include <sys/types.h>
#include <vector>

namespace sf {

constexpr float kPttHoldS = 0.35f;
constexpr float kPttMaxS = 20.f;
constexpr int kPttRingMax = 16;
constexpr unsigned short kHapticPttEngageUs = 2000;
constexpr unsigned short kHapticPttReleaseUs = 800;
constexpr const char* kPttListeningText = "Listening...";
constexpr const char* kPttTypingText = "• • •";

enum class TriggerChord { BothGrips, LeftGripTrigger, RightGripTrigger };
enum class TriggerState { Idle, Arming, Listening };

struct TriggerPrefs {
  bool enabled = true;
  TriggerChord chord = TriggerChord::BothGrips;
  float hold_s = kPttHoldS;
  float max_s = kPttMaxS;
  std::string webhook_url;
};

struct TriggerEvent {
  std::string id;
  double timestamp_ms = 0;
  std::string chord;
  float duration_s = 0.f;
  std::string audio_path;
  PoseSample hmd_pose;
  std::string pointing_hand;
  Vec3 pointing_origin;
  Vec3 pointing_direction{0.f, 0.f, -1.f};
  int surfaces_count = 0;
  bool acknowledged = false;
};

struct TriggerStep {
  bool engaged = false;
  bool released = false;
  bool wake_cursor = false;
  bool clear_listening = false;
  std::vector<std::string> haptic_hands;
  unsigned short haptic_us = 0;
  std::string bubble_text;
  std::string bubble_kind;
  float bubble_ttl_s = 0.f;
};

class HeadsetTrigger {
 public:
  HeadsetTrigger();
  ~HeadsetTrigger();

  HeadsetTrigger(const HeadsetTrigger&) = delete;
  HeadsetTrigger& operator=(const HeadsetTrigger&) = delete;

  void load_from_env();
  Json set_preferences(const Json& params);
  Json poll(const Json& params);
  Json status_json() const;
  Json preferences_json() const;

  TriggerStep step(float dt, const std::vector<ControllerSample>& controllers,
                   const PoseSample& hmd, int surfaces_count, bool any_grabbed,
                   bool mock_audio);

  void shutdown();

  TriggerState state() const { return state_; }
  const char* state_name() const;
  const TriggerPrefs& prefs() const { return prefs_; }
  int pending_count() const;

 private:
  bool chord_held(const std::vector<ControllerSample>& controllers, bool any_grabbed) const;
  std::vector<std::string> chord_hands(const std::vector<ControllerSample>& controllers) const;
  void capture_snapshot(const std::vector<ControllerSample>& controllers, const PoseSample& hmd,
                        int surfaces_count);
  void engage(const std::vector<ControllerSample>& controllers, const PoseSample& hmd,
              int surfaces_count, bool mock_audio, TriggerStep* out);
  void finish_listen(TriggerStep* out, bool still_held);
  bool spawn_recorder(const std::string& path);
  void stop_recorder();
  void reap_recorder();
  Json event_json(const TriggerEvent& ev) const;
  static const char* chord_name(TriggerChord chord);
  static bool parse_chord(const std::string& name, TriggerChord* out);
  static bool webhook_url_ok(const std::string& url);

  TriggerPrefs prefs_;
  TriggerState state_ = TriggerState::Idle;
  bool wait_for_release_ = false;
  float arm_s_ = 0.f;
  float listen_s_ = 0.f;
  int next_id_ = 1;
  pid_t record_pid_ = -1;
  TriggerEvent live_;
  std::vector<TriggerEvent> events_;
};

}  // namespace sf
