#include "sf_scene.hpp"

#include "sf_png.hpp"
#include "sf_raster.hpp"

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <sstream>

namespace sf {
namespace {

constexpr const char* kCursorKey = "steam.frame.mcp.cursor";

Vec3 json_xyz(const Json& params, Vec3 fallback) {
  Vec3 v = fallback;
  if (params.has("x")) v.x = static_cast<float>(params.at("x").as_number(v.x));
  if (params.has("y")) v.y = static_cast<float>(params.at("y").as_number(v.y));
  if (params.has("z")) v.z = static_cast<float>(params.at("z").as_number(v.z));
  if (params.at("position").is_object()) {
    const Json& p = params.at("position");
    if (p.has("x")) v.x = static_cast<float>(p.at("x").as_number(v.x));
    if (p.has("y")) v.y = static_cast<float>(p.at("y").as_number(v.y));
    if (p.has("z")) v.z = static_cast<float>(p.at("z").as_number(v.z));
  }
  return v;
}

bool has_explicit_xyz(const Json& params) {
  if (params.has("x") && params.has("y") && params.has("z")) return true;
  const Json& p = params.at("position");
  return p.is_object() && p.has("x") && p.has("y") && p.has("z");
}

Color parse_color(const Json& params, Color fallback) {
  Color c = fallback;
  if (params.at("color").is_object()) {
    const Json& col = params.at("color");
    c.r = static_cast<uint8_t>(col.at("r").as_number(c.r));
    c.g = static_cast<uint8_t>(col.at("g").as_number(c.g));
    c.b = static_cast<uint8_t>(col.at("b").as_number(c.b));
    c.a = static_cast<uint8_t>(col.at("a").as_number(c.a));
  }
  return c;
}

float env_float(const char* name, float fallback, float lo, float hi) {
  const char* env = std::getenv(name);
  if (!env || !*env) return fallback;
  char* end = nullptr;
  const float v = std::strtof(env, &end);
  if (end == env) return fallback;
  return clampf(v, lo, hi);
}

}  // namespace

Scene::Scene(VrBackend* backend) : backend_(backend), scenegraph_(backend) {
  idle_timeout_s_ = env_float("SF_CURSOR_IDLE_S", kCursorIdleTimeoutS, 0.f, 60.f);
  fade_duration_s_ = env_float("SF_CURSOR_FADE_S", kCursorFadeDurationS, 0.f, 5.f);
  last_activity_ = std::chrono::steady_clock::now();
}

Json Scene::vec_json(Vec3 v) const {
  Json o = Json::object();
  o.set("x", Json(v.x));
  o.set("y", Json(v.y));
  o.set("z", Json(v.z));
  return o;
}

Json Scene::uv_json(Vec2 uv) const {
  Json o = Json::object();
  o.set("u", Json(uv.x));
  o.set("v", Json(uv.y));
  return o;
}

Json Scene::hit_json(const OverlayHit& hit) const {
  if (!hit.hit) return Json(nullptr);
  Json o = Json::object();
  o.set("overlay_key", Json(hit.overlay_key));
  o.set("name", Json(hit.overlay_name));
  o.set("point", vec_json(hit.point));
  o.set("normal", vec_json(hit.normal));
  o.set("distance_m", Json(hit.distance_m));
  o.set("uv", uv_json(hit.uv));
  return o;
}

Json Scene::controller_json(const ControllerSample& c) const {
  Json item = Json::object();
  item.set("role", Json(c.role));
  item.set("connected", Json(c.connected));
  item.set("valid", Json(c.pose.valid));
  item.set("pose", pose_json(c.pose));
  item.set("origin", vec_json(c.origin));
  item.set("direction", vec_json(c.direction));
  item.set("tip_calibrated", Json(c.tip_calibrated));
  Json buttons = Json::object();
  buttons.set("trigger", Json(c.trigger));
  buttons.set("grip", Json(c.grip));
  buttons.set("menu", Json(c.menu));
  buttons.set("trigger_value", Json(c.trigger_value));
  item.set("buttons", std::move(buttons));
  item.set("hit", hit_json(c.hit));
  if (c.connected && c.pose.valid) {
    const Vec3 aim =
        c.hit.hit ? c.hit.point : open_air_aim_point(c.origin, c.direction, kOpenAirAimDistanceM);
    item.set("aim_point", vec_json(aim));
  } else {
    item.set("aim_point", Json(nullptr));
  }
  return item;
}

Json Scene::projection_json(const HmdProjection& p) const {
  auto eye_json = [](const HmdProjection::Eye& e) {
    Json o = Json::object();
    o.set("left", Json(static_cast<double>(e.left)));
    o.set("right", Json(static_cast<double>(e.right)));
    o.set("top", Json(static_cast<double>(e.top)));
    o.set("bottom", Json(static_cast<double>(e.bottom)));
    o.set("eye_to_head_x", Json(static_cast<double>(e.eye_to_head_x)));
    return o;
  };
  Json o = Json::object();
  o.set("left_eye", eye_json(p.left_eye));
  o.set("right_eye", eye_json(p.right_eye));
  o.set("screenshot_fov_h_deg", Json(static_cast<double>(p.screenshot_fov_h_deg)));
  o.set("screenshot_fov_v_deg", Json(static_cast<double>(p.screenshot_fov_v_deg)));
  return o;
}

Json Scene::pose_json(const PoseSample& p) const {
  Json o = Json::object();
  o.set("valid", Json(p.valid));
  o.set("position", vec_json(p.position));
  Json q = Json::object();
  q.set("w", Json(p.orientation.w));
  q.set("x", Json(p.orientation.x));
  q.set("y", Json(p.orientation.y));
  q.set("z", Json(p.orientation.z));
  o.set("orientation", std::move(q));
  Json matrix = Json::array();
  for (int r = 0; r < 3; ++r) {
    Json row = Json::array();
    for (int c = 0; c < 4; ++c) {
      row.push(Json(p.matrix.m[r][c]));
    }
    matrix.push(std::move(row));
  }
  o.set("matrix", std::move(matrix));
  return o;
}

Json Scene::chaperone_json(const ChaperoneBounds& b, bool fallback) const {
  Json o = Json::object();
  o.set("valid", Json(b.valid));
  o.set("min_x", Json(b.min_x));
  o.set("max_x", Json(b.max_x));
  o.set("min_z", Json(b.min_z));
  o.set("max_z", Json(b.max_z));
  o.set("play_width", Json(b.play_width));
  o.set("play_depth", Json(b.play_depth));
  o.set("floor_y", Json(b.floor_y));
  o.set("file_fallback", Json(fallback));
  return o;
}

Json Scene::ping() const {
  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("backend", Json(backend_ ? backend_->name() : "none"));
  r.set("ready", Json(backend_ && backend_->ready()));
  return r;
}

Json Scene::spatial_state() {
  std::lock_guard<std::mutex> lock(mu_);
  Json r = Json::object();
  r.set("backend", Json(backend_->name()));
  Json hmd = pose_json(backend_->hmd_pose());
  hmd.set("projection", projection_json(backend_->hmd_projection()));
  r.set("hmd", std::move(hmd));
  ControllerSample left;
  left.role = "left";
  ControllerSample right;
  right.role = "right";
  for (const auto& c : backend_->controllers()) {
    if (c.role == "left")
      left = c;
    else if (c.role == "right")
      right = c;
  }
  Json controllers = Json::object();
  controllers.set("left", controller_json(left));
  controllers.set("right", controller_json(right));
  r.set("controllers", std::move(controllers));
  bool fallback = false;
  r.set("chaperone", chaperone_json(backend_->chaperone(&fallback), fallback));
  Json overlays = Json::array();
  for (const auto& o : backend_->overlays()) {
    Json item = Json::object();
    item.set("key", Json(o.key));
    item.set("name", Json(o.name));
    item.set("visible", Json(o.visible));
    item.set("width_m", Json(o.width_m));
    item.set("transform_type", Json(o.transform_type));
    item.set("pose", pose_json(o.pose));
    item.set("pose_source", Json("GetTransformForOverlayCoordinates"));
    item.set("flags", Json(static_cast<int>(o.flags)));
    item.set("sort_order", Json(static_cast<int>(o.sort_order)));
    item.set("steam_frame_flags", Json(static_cast<double>(o.steam_frame_flags)));
    overlays.push(std::move(item));
  }
  r.set("overlays", std::move(overlays));
  Json cursor = Json::object();
  cursor.set("visible", Json(cursor_visible_ && cursor_alpha_ > 0.01f));
  cursor.set("position", vec_json(current_cursor_pos()));
  cursor.set("gliding", Json(gliding_));
  cursor.set("alpha", Json(cursor_alpha_));
  cursor.set("status", Json(cursor_status_));
  cursor.set("label", Json(format_cursor_label(cursor_status_)));
  cursor.set("idle_timeout_s", Json(idle_timeout_s_));
  r.set("cursor", std::move(cursor));
  Json drawings = Json::array();
  for (const auto& kv : drawings_) {
    Json d = Json::object();
    d.set("id", Json(kv.second.id));
    d.set("kind", Json(kv.second.kind));
    d.set("overlay_key", Json(kv.second.overlay_key));
    d.set("position", vec_json(kv.second.position));
    d.set("width_m", Json(kv.second.width_m));
    drawings.push(std::move(d));
  }
  r.set("drawings", std::move(drawings));
  r.set("models", scenegraph_.list_models());
  return r;
}

namespace {

std::string default_capture_png_path(const char* filename) {
  std::filesystem::path dir;
  if (const char* runtime = std::getenv("XDG_RUNTIME_DIR")) {
    dir = std::filesystem::path(runtime) / "steam-frame-mcp";
  } else {
    dir = "/tmp/steam-frame-mcp";
  }
  std::error_code ec;
  std::filesystem::create_directories(dir, ec);
  return (dir / filename).string();
}

std::string screenshot_output_path(const Json& params, const std::string& fallback) {
  std::string path = params.at("output_path").as_string("");
  if (path.empty() && params.at("path").is_string()) {
    path = params.at("path").as_string("");
  }
  if (path.empty()) path = fallback;
  return path;
}

}  // namespace

Json Scene::capture_headset_view(const Json& params) {
  const auto t0 = std::chrono::steady_clock::now();
  std::lock_guard<std::mutex> lock(mu_);
  std::string path = screenshot_output_path(params, default_capture_png_path("headset_view.png"));

  HeadsetViewFrame frame = backend_->read_headset_view();
  int out_w = frame.width;
  int out_h = frame.height;
  std::vector<uint8_t> pixels = frame.rgba;
  bool non_blank = false;
  if (out_w > 0 && out_h > 0 && !pixels.empty()) {
    non_blank = !rgba_is_uniform(pixels.data(), out_w, out_h);
    RgbaImage cropped = crop_letterbox(pixels.data(), out_w, out_h);
    if (cropped.width > 0 && cropped.height > 0 && !cropped.rgba.empty()) {
      pixels = std::move(cropped.rgba);
      out_w = cropped.width;
      out_h = cropped.height;
      if (non_blank) {
        non_blank = !rgba_is_uniform(pixels.data(), out_w, out_h);
      }
    }
  }

  std::string err = frame.error;
  bool wrote = false;
  if (!pixels.empty() && out_w > 0 && out_h > 0) {
    std::string png_err;
    wrote = write_png_rgba(path, out_w, out_h, pixels.data(), &png_err);
    if (!wrote && err.empty()) err = png_err;
  } else if (err.empty()) {
    err = frame.found ? "empty headset view buffer" : "system.HeadsetView not found";
  }

  const float ms = std::chrono::duration<float, std::milli>(std::chrono::steady_clock::now() - t0)
                       .count();
  Json r = Json::object();
  r.set("ok", Json(wrote));
  r.set("visible", Json(frame.visible));
  r.set("non_blank", Json(non_blank));
  r.set("width", Json(out_w));
  r.set("height", Json(out_h));
  r.set("latency_ms", Json(static_cast<double>(ms)));
  r.set("path", Json(path));
  if (!err.empty()) r.set("error", Json(err));
  return r;
}

Json Scene::capture_vr_screenshot(const Json& params) {
  const auto t0 = std::chrono::steady_clock::now();
  std::lock_guard<std::mutex> lock(mu_);
  std::string path = screenshot_output_path(params, default_capture_png_path("vr_screenshot.png"));
  VrScreenshotFrame frame = backend_->capture_vr_screenshot(path);
  const float ms = std::chrono::duration<float, std::milli>(std::chrono::steady_clock::now() - t0)
                       .count();
  Json r = Json::object();
  r.set("ok", Json(frame.ok));
  r.set("path", Json(frame.path.empty() ? path : frame.path));
  r.set("width", Json(frame.width));
  r.set("height", Json(frame.height));
  r.set("latency_ms", Json(static_cast<double>(ms)));
  r.set("source", Json("vr_screenshot"));
  if (!frame.error.empty()) r.set("error", Json(frame.error));
  return r;
}

Vec3 Scene::current_cursor_pos() const {
  if (!gliding_) return cursor_pos_;
  const auto now = std::chrono::steady_clock::now();
  const float elapsed =
      std::chrono::duration<float>(now - glide_start_).count();
  const float t = ease_in_out(elapsed / std::max(0.05f, glide_duration_s_));
  return lerp(glide_from_, glide_to_, t);
}

bool Scene::refresh_cursor_texture(std::string* error) {
  if (rendered_status_ == cursor_status_) return true;
  OverlayTexture tex = render_cursor_orb(320, cursor_status_);
  if (!backend_->set_overlay_texture(kCursorKey, tex, error)) return false;
  rendered_status_ = cursor_status_;
  return true;
}

bool Scene::ensure_cursor(std::string* error) {
  if (!backend_->create_overlay(kCursorKey, "Frame MCP Cursor", 0.16f, error)) {
    return false;
  }
  return refresh_cursor_texture(error);
}

void Scene::set_cursor_status(const std::string& status) {
  cursor_status_ = sanitize_cursor_status(status);
}

void Scene::wake_cursor() {
  last_activity_ = std::chrono::steady_clock::now();
  cursor_alpha_ = 1.f;
  cursor_visible_ = true;
}

void Scene::apply_cursor_pose() {
  PoseSample hmd = backend_->hmd_pose();
  const Vec3 pos = current_cursor_pos();
  Mat34 m = billboard_facing_hmd(pos, hmd.valid ? hmd.position : pos + Vec3{0, 0, 1});
  std::string err;
  backend_->set_overlay_transform(kCursorKey, m, &err);
  backend_->set_overlay_alpha(kCursorKey, cursor_alpha_, &err);
  const bool show = cursor_visible_ && cursor_alpha_ > 0.01f;
  backend_->show_overlay(kCursorKey, show, &err);
}

void Scene::apply_cursor_idle(const std::chrono::steady_clock::time_point& now) {
  if (gliding_ || !cursor_visible_) return;
  const float idle = std::chrono::duration<float>(now - last_activity_).count();
  if (!cursor_status_.empty() && idle >= status_hold_s_) {
    cursor_status_.clear();
    std::string err;
    refresh_cursor_texture(&err);
  }
  const float alpha = cursor_idle_alpha(idle, idle_timeout_s_, fade_duration_s_);
  cursor_alpha_ = alpha;
  if (alpha <= 0.01f) {
    cursor_alpha_ = 0.f;
    cursor_visible_ = false;
    cursor_status_.clear();
  }
}

StagingInput Scene::make_staging_input() {
  StagingInput in;
  PoseSample hmd = backend_->hmd_pose();
  in.hmd_position = hmd.position;
  in.hmd_pose = hmd.matrix;
  bool fallback = false;
  in.chaperone = backend_->chaperone(&fallback);
  for (const auto& o : backend_->overlays()) {
    if (!o.visible) continue;
    if (o.key == kCursorKey) continue;
    if (is_helper_overlay_key(o.key)) continue;
    if (o.key.find(".cursor.") != std::string::npos) continue;
    PanelPose p;
    p.key = o.key;
    p.position = o.pose.position;
    p.width_m = o.width_m;
    in.panels.push_back(p);
  }
  for (const auto& kv : drawings_) {
    bool already = false;
    for (const auto& panel : in.panels) {
      if (panel.key == kv.second.overlay_key) {
        already = true;
        break;
      }
    }
    if (already) continue;
    PanelPose p;
    p.key = kv.second.overlay_key;
    p.position = kv.second.position;
    p.width_m = kv.second.width_m;
    in.panels.push_back(p);
  }
  for (const auto& model : scenegraph_.models()) {
    PanelPose p;
    p.key = "steam.frame.mcp.model." + model.id;
    p.position = model.position;
    p.width_m = std::max(model.scale.x, std::max(model.scale.y, model.scale.z));
    in.panels.push_back(p);
  }
  return in;
}

Vec3 Scene::resolve_target(const Json& params, bool* staged, StagingResult* staging) {
  if (staged) *staged = false;
  if (has_explicit_xyz(params) && !params.at("auto_stage").as_bool(false)) {
    return json_xyz(params, cursor_pos_);
  }
  StagingResult s = compute_staging_point(make_staging_input());
  if (staging) *staging = s;
  if (staged) *staged = true;
  return s.point;
}

Json Scene::cursor_state() const {
  std::lock_guard<std::mutex> lock(mu_);
  Json r = Json::object();
  r.set("visible", Json(cursor_visible_ && cursor_alpha_ > 0.01f));
  r.set("position", vec_json(current_cursor_pos()));
  r.set("gliding", Json(gliding_));
  r.set("alpha", Json(cursor_alpha_));
  r.set("status", Json(cursor_status_));
  r.set("label", Json(format_cursor_label(cursor_status_)));
  return r;
}

Json Scene::cursor_glide(const Json& params) {
  std::lock_guard<std::mutex> lock(mu_);
  if (params.has("status") && params.at("status").is_string()) {
    set_cursor_status(params.at("status").as_string());
  } else if (params.has("label") && params.at("label").is_string()) {
    set_cursor_status(params.at("label").as_string());
  }
  if (params.has("idle_timeout_s")) {
    idle_timeout_s_ = clampf(static_cast<float>(params.at("idle_timeout_s").as_number(idle_timeout_s_)),
                             0.f, 60.f);
  }
  if (params.has("fade_duration_s")) {
    fade_duration_s_ =
        clampf(static_cast<float>(params.at("fade_duration_s").as_number(fade_duration_s_)), 0.f, 5.f);
  }
  std::string err;
  if (!ensure_cursor(&err)) {
    Json r = Json::object();
    r.set("ok", Json(false));
    r.set("error", Json(err));
    return r;
  }
  bool staged = false;
  StagingResult staging;
  Vec3 target = resolve_target(params, &staged, &staging);
  glide_from_ = current_cursor_pos();
  glide_to_ = target;
  glide_duration_s_ = static_cast<float>(params.at("duration_s").as_number(0.45));
  wake_cursor();
  if (glide_duration_s_ <= 0.f) {
    gliding_ = false;
    cursor_pos_ = target;
    glide_duration_s_ = 0.f;
  } else {
    if (glide_duration_s_ < 0.05f) glide_duration_s_ = 0.05f;
    gliding_ = true;
    glide_start_ = std::chrono::steady_clock::now();
    cursor_pos_ = glide_from_;
  }
  apply_cursor_pose();

  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("from", vec_json(glide_from_));
  r.set("to", vec_json(glide_to_));
  r.set("staged", Json(staged));
  r.set("duration_s", Json(glide_duration_s_));
  r.set("status", Json(cursor_status_));
  r.set("label", Json(format_cursor_label(cursor_status_)));
  r.set("alpha", Json(cursor_alpha_));
  if (staged) {
    r.set("stage_reason", Json(staging.reason));
    r.set("avoided_panels", Json(staging.avoided_panels));
    r.set("clamped", Json(staging.clamped));
  }
  return r;
}

Json Scene::cursor_hide() {
  std::lock_guard<std::mutex> lock(mu_);
  cursor_visible_ = false;
  gliding_ = false;
  cursor_alpha_ = 0.f;
  cursor_status_.clear();
  std::string err;
  backend_->set_overlay_alpha(kCursorKey, 0.f, &err);
  backend_->show_overlay(kCursorKey, false, &err);
  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("visible", Json(false));
  r.set("alpha", Json(0.0));
  return r;
}

Json Scene::stage_point(const Json& params) {
  (void)params;
  std::lock_guard<std::mutex> lock(mu_);
  StagingResult s = compute_staging_point(make_staging_input());
  Json r = Json::object();
  r.set("point", vec_json(s.point));
  r.set("avoided_panels", Json(s.avoided_panels));
  r.set("clamped", Json(s.clamped));
  r.set("reason", Json(s.reason));
  return r;
}

Json Scene::draw_callout(const Json& params) {
  std::lock_guard<std::mutex> lock(mu_);
  const bool cursor_first =
      params.at("move_cursor").as_bool(params.at("cursor_first").as_bool(true));
  if (params.has("status") && params.at("status").is_string()) {
    set_cursor_status(params.at("status").as_string());
  } else if (cursor_first) {
    set_cursor_status("drawing");
  }
  bool staged = false;
  StagingResult staging;
  Vec3 target = resolve_target(params, &staged, &staging);

  std::string err;
  if (!ensure_cursor(&err)) {
    Json r = Json::object();
    r.set("ok", Json(false));
    r.set("error", Json(err));
    return r;
  }
  if (cursor_first) {
    glide_from_ = current_cursor_pos();
    glide_to_ = target;
    glide_duration_s_ = 0.35f;
    gliding_ = true;
    glide_start_ = std::chrono::steady_clock::now();
    wake_cursor();
    // Snap for RPC determinism after requesting the glide; tick() continues easing.
    cursor_pos_ = target;
    gliding_ = false;
    apply_cursor_pose();
  }

  const std::string id = params.at("id").as_string("callout-" + std::to_string(next_id_++));
  const std::string key = "steam.frame.mcp." + id;
  const std::string title = params.at("title").as_string("Callout");
  const std::string body = params.at("body").as_string("");
  const std::string badge = params.at("badge").as_string("");
  Color accent = parse_color(params, {56, 189, 248, 255});
  OverlayTexture tex = render_callout(title, body, badge, accent);
  if (!backend_->create_overlay(key, title, 0.45f, &err) ||
      !backend_->set_overlay_texture(key, tex, &err)) {
    Json r = Json::object();
    r.set("ok", Json(false));
    r.set("error", Json(err));
    return r;
  }
  PoseSample hmd = backend_->hmd_pose();
  Mat34 m = billboard_facing_hmd(target, hmd.position);
  backend_->set_overlay_transform(key, m, &err);
  backend_->show_overlay(key, true, &err);

  Drawing d;
  d.id = id;
  d.kind = "callout";
  d.overlay_key = key;
  d.position = target;
  d.width_m = 0.45f;
  drawings_[id] = d;

  if (cursor_first) {
    const Vec3 right = hmd_right(hmd.matrix);
    Vec3 to_hmd = hmd.position - target;
    const float len = length(to_hmd);
    if (len > 1e-4f) to_hmd = to_hmd * (1.f / len);
    cursor_pos_ = target + right * (0.45f * 0.55f) + Vec3{0.f, -0.10f, 0.f} + to_hmd * 0.03f;
    wake_cursor();
    apply_cursor_pose();
  }

  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("id", Json(id));
  r.set("position", vec_json(target));
  r.set("cursor_first", Json(cursor_first));
  r.set("staged", Json(staged));
  r.set("cursor", vec_json(current_cursor_pos()));
  r.set("status", Json(cursor_status_));
  r.set("label", Json(format_cursor_label(cursor_status_)));
  return r;
}

Json Scene::draw_3d_object(const Json& params) {
  std::lock_guard<std::mutex> lock(mu_);
  const bool cursor_first =
      params.at("move_cursor").as_bool(params.at("cursor_first").as_bool(true));
  if (params.has("status") && params.at("status").is_string()) {
    set_cursor_status(params.at("status").as_string());
  } else if (cursor_first) {
    set_cursor_status("drawing");
  }
  bool staged = false;
  StagingResult staging;
  Vec3 target = resolve_target(params, &staged, &staging);
  std::string err;
  if (!ensure_cursor(&err)) {
    Json r = Json::object();
    r.set("ok", Json(false));
    r.set("error", Json(err));
    return r;
  }
  if (cursor_first) {
    cursor_pos_ = target;
    gliding_ = false;
    wake_cursor();
    apply_cursor_pose();
  }
  std::string kind = params.at("kind").as_string(params.at("shape").as_string("cube"));
  if (kind != "cube" && kind != "sphere" && kind != "pyramid" && kind != "ring") {
    kind = "cube";
  }
  const std::string id = params.at("id").as_string("object-" + std::to_string(next_id_++));
  const std::string key = "steam.frame.mcp." + id;
  Color color = parse_color(params, {56, 189, 248, 255});
  OverlayTexture tex = render_primitive(kind, color);
  const float width = static_cast<float>(params.at("width_m").as_number(0.28));
  if (!backend_->create_overlay(key, kind, width, &err) ||
      !backend_->set_overlay_texture(key, tex, &err)) {
    Json r = Json::object();
    r.set("ok", Json(false));
    r.set("error", Json(err));
    return r;
  }
  PoseSample hmd = backend_->hmd_pose();
  Mat34 m = billboard_facing_hmd(target, hmd.position);
  backend_->set_overlay_transform(key, m, &err);
  backend_->show_overlay(key, true, &err);
  Drawing d;
  d.id = id;
  d.kind = kind;
  d.overlay_key = key;
  d.position = target;
  d.width_m = width;
  drawings_[id] = d;

  if (cursor_first) {
    const Vec3 right = hmd_right(hmd.matrix);
    Vec3 to_hmd = hmd.position - target;
    const float len = length(to_hmd);
    if (len > 1e-4f) to_hmd = to_hmd * (1.f / len);
    cursor_pos_ = target + right * (width * 0.55f) + Vec3{0.f, -0.10f, 0.f} + to_hmd * 0.03f;
    wake_cursor();
    apply_cursor_pose();
  }

  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("id", Json(id));
  r.set("kind", Json(kind));
  r.set("position", vec_json(target));
  r.set("cursor_first", Json(cursor_first));
  r.set("staged", Json(staged));
  r.set("cursor", vec_json(current_cursor_pos()));
  r.set("status", Json(cursor_status_));
  r.set("label", Json(format_cursor_label(cursor_status_)));
  return r;
}

Json Scene::clear_drawings(const Json& params) {
  std::lock_guard<std::mutex> lock(mu_);
  Json cleared = Json::array();
  if (params.has("id") && params.at("id").is_string() && !params.at("id").as_string().empty()) {
    const std::string id = params.at("id").as_string();
    auto it = drawings_.find(id);
    if (it != drawings_.end()) {
      backend_->destroy_overlay(it->second.overlay_key);
      cleared.push(Json(id));
      drawings_.erase(it);
    }
  } else {
    for (auto& kv : drawings_) {
      backend_->destroy_overlay(kv.second.overlay_key);
      cleared.push(Json(kv.first));
    }
    drawings_.clear();
  }
  const bool include_models = params.at("include_models").as_bool(true);
  Json models_cleared = Json::array();
  if (include_models && !(params.has("id") && params.at("id").is_string() &&
                          !params.at("id").as_string().empty())) {
    for (const auto& m : scenegraph_.models()) models_cleared.push(Json(m.id));
    scenegraph_.clear_3d_models();
  }
  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("cleared", std::move(cleared));
  r.set("cleared_models", std::move(models_cleared));
  r.set("include_models", Json(include_models));
  return r;
}

Json Scene::spawn_3d_model(const Json& params) {
  std::lock_guard<std::mutex> lock(mu_);
  return scenegraph_.spawn_3d_model(params);
}

Json Scene::update_3d_model(const Json& params) {
  std::lock_guard<std::mutex> lock(mu_);
  return scenegraph_.update_3d_model(params);
}

Json Scene::remove_3d_model(const Json& params) {
  std::lock_guard<std::mutex> lock(mu_);
  return scenegraph_.remove_3d_model(params);
}

Json Scene::clear_3d_models(const Json& params) {
  (void)params;
  std::lock_guard<std::mutex> lock(mu_);
  return scenegraph_.clear_3d_models();
}

Json Scene::list_3d_models() const {
  std::lock_guard<std::mutex> lock(mu_);
  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("models", scenegraph_.list_models());
  return r;
}

void Scene::bind_scenegraph_mailbox(IVRMailbox* mailbox) {
  std::lock_guard<std::mutex> lock(mu_);
  scenegraph_.bind_mailbox(mailbox);
}

void Scene::shutdown_scenegraph() {
  std::lock_guard<std::mutex> lock(mu_);
  scenegraph_.shutdown();
}

void Scene::tick() {
  std::lock_guard<std::mutex> lock(mu_);
  const auto now = std::chrono::steady_clock::now();
  if (gliding_) {
    const float elapsed = std::chrono::duration<float>(now - glide_start_).count();
    if (elapsed >= glide_duration_s_) {
      cursor_pos_ = glide_to_;
      gliding_ = false;
      last_activity_ = now;
    } else {
      cursor_pos_ = current_cursor_pos();
    }
  }
  apply_cursor_idle(now);
  if (cursor_visible_ || cursor_alpha_ > 0.01f) {
    apply_cursor_pose();
  }
  PoseSample hmd = backend_->hmd_pose();
  for (auto& kv : drawings_) {
    Mat34 m = billboard_facing_hmd(kv.second.position, hmd.position);
    std::string err;
    backend_->set_overlay_transform(kv.second.overlay_key, m, &err);
  }
}

}  // namespace sf
