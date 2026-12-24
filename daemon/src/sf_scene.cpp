#include "sf_scene.hpp"

#include "sf_raster.hpp"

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

}  // namespace

Scene::Scene(VrBackend* backend) : backend_(backend) {}

Json Scene::vec_json(Vec3 v) const {
  Json o = Json::object();
  o.set("x", Json(v.x));
  o.set("y", Json(v.y));
  o.set("z", Json(v.z));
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
  r.set("hmd", pose_json(backend_->hmd_pose()));
  Json controllers = Json::array();
  for (const auto& c : backend_->controllers()) {
    Json item = Json::object();
    item.set("role", Json(c.role));
    item.set("pose", pose_json(c.pose));
    controllers.push(std::move(item));
  }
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
  cursor.set("visible", Json(cursor_visible_));
  cursor.set("position", vec_json(current_cursor_pos()));
  cursor.set("gliding", Json(gliding_));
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

bool Scene::ensure_cursor(std::string* error) {
  if (!backend_->create_overlay(kCursorKey, "Frame MCP Cursor", 0.16f, error)) {
    return false;
  }
  OverlayTexture tex = render_cursor_orb(320);
  if (!backend_->set_overlay_texture(kCursorKey, tex, error)) return false;
  return true;
}

void Scene::apply_cursor_pose() {
  PoseSample hmd = backend_->hmd_pose();
  const Vec3 pos = current_cursor_pos();
  Mat34 m = billboard_facing_hmd(pos, hmd.valid ? hmd.position : pos + Vec3{0, 0, 1});
  std::string err;
  backend_->set_overlay_transform(kCursorKey, m, &err);
  backend_->show_overlay(kCursorKey, cursor_visible_, &err);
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
  r.set("visible", Json(cursor_visible_));
  r.set("position", vec_json(current_cursor_pos()));
  r.set("gliding", Json(gliding_));
  return r;
}

Json Scene::cursor_glide(const Json& params) {
  std::lock_guard<std::mutex> lock(mu_);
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
  if (glide_duration_s_ < 0.05f) glide_duration_s_ = 0.05f;
  gliding_ = true;
  glide_start_ = std::chrono::steady_clock::now();
  cursor_visible_ = true;
  cursor_pos_ = glide_from_;
  apply_cursor_pose();

  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("from", vec_json(glide_from_));
  r.set("to", vec_json(glide_to_));
  r.set("staged", Json(staged));
  r.set("duration_s", Json(glide_duration_s_));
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
  std::string err;
  backend_->show_overlay(kCursorKey, false, &err);
  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("visible", Json(false));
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
  const bool cursor_first = params.at("cursor_first").as_bool(true);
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
    cursor_visible_ = true;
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
    cursor_visible_ = true;
    apply_cursor_pose();
  }

  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("id", Json(id));
  r.set("position", vec_json(target));
  r.set("cursor_first", Json(cursor_first));
  r.set("staged", Json(staged));
  r.set("cursor", vec_json(current_cursor_pos()));
  return r;
}

Json Scene::draw_3d_object(const Json& params) {
  std::lock_guard<std::mutex> lock(mu_);
  const bool cursor_first = params.at("cursor_first").as_bool(true);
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
    cursor_visible_ = true;
    gliding_ = false;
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
    cursor_visible_ = true;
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
  Json r = Json::object();
  r.set("ok", Json(true));
  r.set("cleared", std::move(cleared));
  return r;
}

void Scene::tick() {
  std::lock_guard<std::mutex> lock(mu_);
  if (gliding_) {
    const auto now = std::chrono::steady_clock::now();
    const float elapsed = std::chrono::duration<float>(now - glide_start_).count();
    if (elapsed >= glide_duration_s_) {
      cursor_pos_ = glide_to_;
      gliding_ = false;
    } else {
      cursor_pos_ = current_cursor_pos();
    }
  }
  if (cursor_visible_) {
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
