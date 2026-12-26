#include "sf_json.hpp"

#include <cmath>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>
#include <vector>

static int fail(const char* msg) {
  std::fprintf(stderr, "rpc smoke failed: %s\n", msg);
  return 1;
}

static std::string rpc(const std::string& sock, const std::string& line) {
  int fd = socket(AF_UNIX, SOCK_STREAM, 0);
  if (fd < 0) return {};
  sockaddr_un addr{};
  addr.sun_family = AF_UNIX;
  std::snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", sock.c_str());
  if (connect(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
    close(fd);
    return {};
  }
  std::string payload = line;
  payload.push_back('\n');
  if (write(fd, payload.data(), payload.size()) < 0) {
    close(fd);
    return {};
  }
  std::string out;
  char buf[512];
  while (true) {
    const ssize_t n = read(fd, buf, sizeof(buf));
    if (n <= 0) break;
    out.append(buf, static_cast<size_t>(n));
    if (out.find('\n') != std::string::npos) break;
  }
  close(fd);
  return out;
}

int main(int argc, char** argv) {
  if (argc < 2) return fail("missing daemon path");
  const std::string daemon = argv[1];
  const std::string sock = std::string("/tmp/sf-mcp-rpc-smoke-") + std::to_string(getpid()) + ".sock";
  unlink(sock.c_str());

  pid_t pid = fork();
  if (pid < 0) return fail("fork");
  if (pid == 0) {
    execl(daemon.c_str(), daemon.c_str(), "--mock", "--socket", sock.c_str(), static_cast<char*>(nullptr));
    _exit(127);
  }

  std::string reply;
  for (int i = 0; i < 50; ++i) {
    std::this_thread::sleep_for(std::chrono::milliseconds(40));
    reply = rpc(sock, "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"ping\",\"params\":{}}");
    if (!reply.empty()) break;
  }
  int status = 0;
  auto stop = [&]() {
    kill(pid, SIGTERM);
    waitpid(pid, &status, 0);
    unlink(sock.c_str());
  };
  if (reply.empty()) {
    stop();
    return fail("no ping reply");
  }
  std::string err;
  sf::Json ping = sf::Json::parse(reply, &err);
  if (!ping.at("result").at("ok").as_bool()) {
    stop();
    return fail("ping not ok");
  }

  reply = rpc(sock, "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"get_spatial_state\",\"params\":{}}");
  sf::Json state = sf::Json::parse(reply, &err);
  if (state.at("result").at("overlays").items().empty()) {
    stop();
    return fail("expected overlays");
  }
  const sf::Json& left = state.at("result").at("controllers").at("left");
  const sf::Json& right = state.at("result").at("controllers").at("right");
  if (!left.at("connected").as_bool() || !left.at("hit").is_object()) {
    stop();
    return fail("expected left controller overlay hit");
  }
  if (left.at("hit").at("overlay_key").as_string() != "valve.steam.gamepadui.main") {
    stop();
    return fail("left laser should hit dashboard overlay");
  }
  if (!right.at("connected").as_bool() || !right.at("hit").is_null()) {
    stop();
    return fail("expected right controller empty-space miss");
  }

  reply = rpc(sock,
              "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"draw_callout\",\"params\":{\"title\":\"Hi\","
              "\"body\":\"Test\",\"cursor_first\":true}}");
  sf::Json drawn = sf::Json::parse(reply, &err);
  if (!drawn.at("result").at("ok").as_bool()) {
    stop();
    return fail("draw_callout");
  }
  const std::string callout_id = drawn.at("result").at("id").as_string();
  reply = rpc(sock, std::string("{\"jsonrpc\":\"2.0\",\"id\":31,\"method\":\"scroll_callout\","
                                "\"params\":{\"id\":\"") +
                        callout_id + "\",\"scroll_offset\":0}}");
  sf::Json scrolled = sf::Json::parse(reply, &err);
  if (!scrolled.at("result").at("ok").as_bool() ||
      scrolled.at("result").at("scroll_offset").as_int() != 0) {
    stop();
    return fail("scroll_callout");
  }

  reply = rpc(sock,
              "{\"jsonrpc\":\"2.0\",\"id\":4,\"method\":\"spawn_3d_model\",\"params\":{"
              "\"source\":\"unit_cube\",\"x\":0.1,\"y\":1.2,\"z\":-0.8,\"scale\":0.2}}");
  sf::Json spawned = sf::Json::parse(reply, &err);
  if (!spawned.at("result").at("ok").as_bool()) {
    stop();
    return fail("spawn_3d_model");
  }
  const std::string model_id = spawned.at("result").at("id").as_string();
  reply = rpc(sock, std::string("{\"jsonrpc\":\"2.0\",\"id\":41,\"method\":\"set_frozen\","
                                "\"params\":{\"id\":\"") +
                        model_id + "\",\"kind\":\"model\",\"frozen\":true}}");
  sf::Json frozen = sf::Json::parse(reply, &err);
  if (!frozen.at("result").at("ok").as_bool() || !frozen.at("result").at("frozen").as_bool()) {
    stop();
    return fail("set_frozen");
  }
  reply = rpc(sock, "{\"jsonrpc\":\"2.0\",\"id\":42,\"method\":\"list_frozen\",\"params\":{}}");
  sf::Json listed_frozen = sf::Json::parse(reply, &err);
  if (!listed_frozen.at("result").at("ok").as_bool() ||
      listed_frozen.at("result").at("count").as_int() < 1) {
    stop();
    return fail("list_frozen");
  }
  reply = rpc(sock, std::string("{\"jsonrpc\":\"2.0\",\"id\":43,\"method\":\"unfreeze\","
                                "\"params\":{\"id\":\"") +
                        model_id + "\"}}");
  sf::Json thawed = sf::Json::parse(reply, &err);
  if (!thawed.at("result").at("ok").as_bool() || thawed.at("result").at("frozen").as_bool()) {
    stop();
    return fail("unfreeze");
  }

  reply = rpc(sock, "{\"jsonrpc\":\"2.0\",\"id\":5,\"method\":\"get_spatial_state\",\"params\":{}}");
  sf::Json with_model = sf::Json::parse(reply, &err);
  if (with_model.at("result").at("models").items().empty()) {
    stop();
    return fail("expected models in spatial state");
  }

  reply = rpc(sock, "{\"jsonrpc\":\"2.0\",\"id\":6,\"method\":\"clear_drawings\",\"params\":{}}");

  const std::string png_path =
      std::string("/tmp/sf-mcp-rpc-headset-") + std::to_string(getpid()) + ".png";
  const std::string cap_req =
      std::string("{\"jsonrpc\":\"2.0\",\"id\":7,\"method\":\"capture_headset_view\",\"params\":{"
                  "\"output_path\":\"") +
      png_path + "\"}}";
  reply = rpc(sock, cap_req);
  sf::Json captured = sf::Json::parse(reply, &err);
  if (!captured.at("result").at("ok").as_bool() || !captured.at("result").at("non_blank").as_bool()) {
    unlink(png_path.c_str());
    stop();
    return fail("capture_headset_view");
  }
  if (captured.at("result").at("width").as_int() != 1920 ||
      captured.at("result").at("height").as_int() != 1080) {
    unlink(png_path.c_str());
    stop();
    return fail("capture_headset_view size");
  }
  unlink(png_path.c_str());

  const std::string ss_path =
      std::string("/tmp/sf-mcp-rpc-vr-ss-") + std::to_string(getpid()) + ".png";
  const std::string ss_req =
      std::string("{\"jsonrpc\":\"2.0\",\"id\":8,\"method\":\"capture_vr_screenshot\",\"params\":{"
                  "\"output_path\":\"") +
      ss_path + "\"}}";
  reply = rpc(sock, ss_req);
  sf::Json shot = sf::Json::parse(reply, &err);
  if (!shot.at("result").at("ok").as_bool() ||
      shot.at("result").at("source").as_string() != "vr_screenshot") {
    unlink(ss_path.c_str());
    stop();
    return fail("capture_vr_screenshot");
  }
  if (shot.at("result").at("width").as_int() != 960 ||
      shot.at("result").at("height").as_int() != 1080) {
    unlink(ss_path.c_str());
    stop();
    return fail("capture_vr_screenshot size");
  }
  unlink(ss_path.c_str());

  reply = rpc(sock,
              "{\"jsonrpc\":\"2.0\",\"id\":9,\"method\":\"show_toast\",\"params\":{"
              "\"text\":\"Screenshot captured\"}}");
  sf::Json toast = sf::Json::parse(reply, &err);
  if (!toast.at("result").at("ok").as_bool() ||
      toast.at("result").at("notification_id").as_int() < 1) {
    stop();
    return fail("show_toast");
  }

  const sf::Json& proj = state.at("result").at("hmd").at("projection");
  if (std::fabs(proj.at("screenshot_fov_h_deg").as_number() - 85.0) > 1e-3) {
    stop();
    return fail("hmd.projection");
  }

  stop();
  std::printf("rpc smoke passed\n");
  return 0;
}
