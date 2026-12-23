#include "sf_json.hpp"
#include "sf_math.hpp"
#include "sf_raster.hpp"
#include "sf_scene.hpp"
#include "sf_spatial.hpp"
#include "sf_vr.hpp"

#include "ei_input.hpp"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>

static int g_fails = 0;

#define CHECK(cond)                                                                          \
  do {                                                                                       \
    if (!(cond)) {                                                                           \
      std::fprintf(stderr, "CHECK failed %s:%d: %s\n", __FILE__, __LINE__, #cond);            \
      ++g_fails;                                                                             \
    }                                                                                        \
  } while (0)

static void test_json() {
  std::string err;
  sf::Json j = sf::Json::parse("{\"a\":1,\"b\":[true,\"x\"],\"c\":null}", &err);
  CHECK(err.empty());
  CHECK(j.at("a").as_int() == 1);
  CHECK(j.at("b").items().size() == 2);
  CHECK(j.at("b").items()[0].as_bool() == true);
  CHECK(j.dump().find("\"a\":1") != std::string::npos);
}

static void test_spatial() {
  sf::StagingInput in;
  in.hmd_position = {0.f, 1.6f, 0.f};
  in.hmd_pose = sf::identity_at(in.hmd_position);
  in.chaperone = sf::chaperone_from_play_area(2.f, 2.f);
  sf::PanelPose panel;
  panel.key = "panel";
  panel.position = {0.f, 1.48f, -1.0f};
  panel.width_m = 1.2f;
  in.panels.push_back(panel);
  sf::StagingResult r = sf::compute_staging_point(in);
  CHECK(r.avoided_panels);
  CHECK(!sf::point_overlaps_panel(r.point, panel, in.clearance_m));
  CHECK(r.point.x >= in.chaperone.min_x + in.inset_m - 1e-4f);
  CHECK(r.point.x <= in.chaperone.max_x - in.inset_m + 1e-4f);

  // Clamp a point outside the play space.
  bool clamped = false;
  sf::Vec3 out = sf::clamp_to_chaperone({5.f, 1.5f, -5.f}, in.chaperone, 0.25f, &clamped);
  CHECK(clamped);
  CHECK(out.x <= 0.75f + 1e-4f);
  CHECK(out.z >= -0.75f - 1e-4f);

  in.chaperone = sf::chaperone_from_play_area(3.f, 3.f);
  sf::PanelPose dash;
  dash.key = "valve.steam.gamepadui.main";
  dash.position = {0.f, 1.48f, -1.0f};
  dash.width_m = 2.67f;
  in.panels = {dash};
  sf::StagingResult wide = sf::compute_staging_point(in);
  CHECK(wide.avoided_panels);
  CHECK(!sf::point_overlaps_panel(wide.point, dash, in.clearance_m));
  CHECK(std::fabs(wide.point.x - dash.position.x) < 0.70f);

  sf::PanelPose callout;
  callout.key = "steam.frame.mcp.callout-1";
  callout.position = wide.point;
  callout.width_m = 0.45f;
  in.panels = {dash, callout};
  sf::StagingResult second = sf::compute_staging_point(in);
  CHECK(!sf::point_overlaps_panel(second.point, callout, in.clearance_m));
  CHECK(!sf::point_overlaps_panel(second.point, dash, in.clearance_m));
  const float neighbor = sf::length(second.point - callout.position);
  CHECK(neighbor > 0.35f);
  CHECK(neighbor < 1.05f);

  in.panels.clear();
  sf::StagingResult first = sf::compute_staging_point(in);
  sf::PanelPose prior;
  prior.key = "steam.frame.mcp.callout-2";
  prior.position = first.point;
  prior.width_m = 0.45f;
  in.panels = {prior};
  sf::StagingResult next = sf::compute_staging_point(in);
  CHECK(std::fabs(sf::length(next.point - first.point) - sf::kNeighborSpacingM) < 0.08f);
}

static void test_vrchap() {
  const char* text = R"({
    "jsonid": "chaperone_info",
    "universes": [{
      "collision_bounds": [
        [[-1.2, 0, -1.0], [-1.2, 2, -1.0], [-1.2, 2, 1.0], [-1.2, 0, 1.0]],
        [[1.2, 0, -1.0], [1.2, 2, -1.0], [1.2, 2, 1.0], [1.2, 0, 1.0]]
      ],
      "play_area": [2.4, 2.0],
      "standing": {"translation": [0,0,0], "yaw": 0}
    }],
    "version": 5
  })";
  sf::ChaperoneBounds b;
  std::string err;
  CHECK(sf::parse_vrchap(text, &b, &err));
  CHECK(b.valid);
  CHECK(std::fabs(b.min_x + 1.2f) < 1e-4f);
  CHECK(std::fabs(b.max_x - 1.2f) < 1e-4f);
  CHECK(sf::chaperone_looks_like_standby_stub(1.0f, 1.0f));
  CHECK(!sf::chaperone_looks_like_standby_stub(2.4f, 2.0f));
}

static void test_raster() {
  auto cursor = sf::render_cursor_orb(64);
  CHECK(cursor.width == 64);
  CHECK(cursor.rgba.size() == 64u * 64u * 4u);
  bool any = false;
  for (uint8_t v : cursor.rgba) {
    if (v) {
      any = true;
      break;
    }
  }
  CHECK(any);
  auto callout = sf::render_callout("Title", "Body text for the card", "AI", {64, 196, 255, 255});
  CHECK(callout.width == 640);
  auto cube = sf::render_primitive("cube", {255, 180, 64, 255});
  CHECK(cube.rgba.size() == 384u * 384u * 4u);
}

static void test_mock_scene() {
  auto backend = sf::make_mock_backend();
  std::string err;
  CHECK(backend->init(&err));
  sf::Scene scene(backend.get());
  sf::Json ping = scene.ping();
  CHECK(ping.at("ok").as_bool());
  CHECK(ping.at("backend").as_string() == "mock");

  sf::Json state = scene.spatial_state();
  CHECK(state.at("overlays").items().size() >= 3);
  bool saw_dashboard = false;
  for (const auto& o : state.at("overlays").items()) {
    CHECK(o.at("pose_source").as_string() == "GetTransformForOverlayCoordinates");
    if (o.at("key").as_string() == "valve.steam.gamepadui.main") {
      saw_dashboard = true;
      CHECK(o.at("transform_type").as_string() == "DashboardTab");
      CHECK(o.at("pose").at("valid").as_bool());
    }
  }
  CHECK(saw_dashboard);

  sf::Json glide_params = sf::Json::object();
  glide_params.set("auto_stage", sf::Json(true));
  sf::Json glide = scene.cursor_glide(glide_params);
  CHECK(glide.at("ok").as_bool());
  CHECK(glide.at("staged").as_bool());

  sf::Json call = sf::Json::object();
  call.set("title", sf::Json("Hello"));
  call.set("body", sf::Json("Spatial callout"));
  call.set("badge", sf::Json("AI"));
  call.set("cursor_first", sf::Json(true));
  sf::Json drawn = scene.draw_callout(call);
  CHECK(drawn.at("ok").as_bool());
  CHECK(drawn.at("cursor_first").as_bool());
  // Cursor-first: cursor lands on the spawned point.
  CHECK(std::fabs(drawn.at("cursor").at("x").as_number() - drawn.at("position").at("x").as_number()) <
        1e-5);
  CHECK(std::fabs(drawn.at("cursor").at("z").as_number() - drawn.at("position").at("z").as_number()) <
        1e-5);

  sf::Json obj = sf::Json::object();
  obj.set("kind", sf::Json("sphere"));
  obj.set("x", sf::Json(0.2));
  obj.set("y", sf::Json(1.3));
  obj.set("z", sf::Json(-0.8));
  obj.set("cursor_first", sf::Json(true));
  sf::Json drawn_obj = scene.draw_3d_object(obj);
  CHECK(drawn_obj.at("ok").as_bool());
  CHECK(drawn_obj.at("kind").as_string() == "sphere");

  sf::Json obj_auto = sf::Json::object();
  obj_auto.set("kind", sf::Json("cube"));
  obj_auto.set("cursor_first", sf::Json(true));
  sf::Json drawn_auto = scene.draw_3d_object(obj_auto);
  CHECK(drawn_auto.at("ok").as_bool());
  const float dx = static_cast<float>(drawn_auto.at("position").at("x").as_number() -
                                     drawn.at("position").at("x").as_number());
  const float dy = static_cast<float>(drawn_auto.at("position").at("y").as_number() -
                                     drawn.at("position").at("y").as_number());
  const float dz = static_cast<float>(drawn_auto.at("position").at("z").as_number() -
                                     drawn.at("position").at("z").as_number());
  CHECK(std::sqrt(dx * dx + dy * dy + dz * dz) > 0.35f);

  sf::Json clear = scene.clear_drawings(sf::Json::object());
  CHECK(clear.at("ok").as_bool());
  CHECK(clear.at("cleared").items().size() == 3);

  sf::Json hide = scene.cursor_hide();
  CHECK(hide.at("ok").as_bool());
  backend->shutdown();
}

static void test_ei_dry_run() {
  sf::EiRequest req;
  req.action = "click";
  req.dry_run = true;
  sf::EiResult r = sf::perform_ei_action(req);
  CHECK(r.ok);
  CHECK(r.backend == "dry-run");
  CHECK(r.disconnected);
  CHECK(!r.connected);
  CHECK(sf::linux_key_code("enter") > 0);
  CHECK(sf::linux_button_code(1) > 0);
}

int main() {
  test_json();
  test_spatial();
  test_vrchap();
  test_raster();
  test_mock_scene();
  test_ei_dry_run();
  if (g_fails) {
    std::fprintf(stderr, "%d checks failed\n", g_fails);
    return 1;
  }
  std::printf("all native checks passed\n");
  return 0;
}
