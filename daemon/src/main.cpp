#include "scenegraph.hpp"
#include "sf_rpc.hpp"
#include "sf_scene.hpp"
#include "sf_type.hpp"
#include "sf_vr.hpp"

#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>

namespace {

sf::RpcServer* g_server = nullptr;

void on_signal(int) {
  if (g_server) g_server->request_stop();
}

void usage(const char* argv0) {
  std::fprintf(stderr,
               "Usage: %s [--socket PATH] [--mock] [--openvr]\n"
               "  Local Unix-domain JSON-RPC daemon for Steam Frame spatial state.\n",
               argv0);
}

}  // namespace

int main(int argc, char** argv) {
  std::string socket_path = sf::default_socket_path();
  bool force_mock = false;
  bool force_openvr = false;
  (void)force_mock;
  for (int i = 1; i < argc; ++i) {
    if (std::strcmp(argv[i], "--socket") == 0 && i + 1 < argc) {
      socket_path = argv[++i];
    } else if (std::strcmp(argv[i], "--mock") == 0) {
      force_mock = true;
    } else if (std::strcmp(argv[i], "--openvr") == 0) {
      force_openvr = true;
    } else if (std::strcmp(argv[i], "--help") == 0) {
      usage(argv[0]);
      return 0;
    } else {
      usage(argv[0]);
      return 2;
    }
  }

  std::unique_ptr<sf::VrBackend> backend;
#ifdef SF_MOCK_OPENVR
  (void)force_openvr;
  backend = sf::make_mock_backend();
#else
  if (force_mock) {
    backend = sf::make_mock_backend();
  } else {
    backend = sf::make_openvr_backend();
  }
#endif

  std::string error;
  if (!backend->init(&error)) {
    std::fprintf(stderr, "VR backend init failed: %s\n", error.c_str());
#ifndef SF_MOCK_OPENVR
    if (!force_openvr) {
      std::fprintf(stderr, "falling back to mock backend\n");
      backend = sf::make_mock_backend();
      if (!backend->init(&error)) {
        std::fprintf(stderr, "mock backend init failed: %s\n", error.c_str());
        return 1;
      }
    } else {
      return 1;
    }
#else
    return 1;
#endif
  }

  sf::Scene scene(backend.get());
  // JSON-RPC: spawn_3d_model, update_3d_model, remove_3d_model, clear_3d_models,
  // list_3d_models, set_frozen, list_frozen, plus models[] on get_spatial_state.
  // IVRMailbox_002 is bound
  // when the live compositor interface exists; mock OpenVR uses an in-memory mailbox.
  if (sf::IVRMailbox* mailbox = sf::openvr_mailbox_interface()) {
    scene.bind_scenegraph_mailbox(mailbox);
  }
  sf::RpcServer server(&scene, socket_path);
  g_server = &server;
  std::signal(SIGINT, on_signal);
  std::signal(SIGTERM, on_signal);
  std::signal(SIGPIPE, SIG_IGN);

  if (!server.start(&error)) {
    std::fprintf(stderr, "RPC start failed: %s\n", error.c_str());
    scene.shutdown_scenegraph();
    backend->shutdown();
    return 1;
  }
  std::fprintf(stderr, "frame-vr-daemon backend=%s socket=%s\n", backend->name(),
               socket_path.c_str());
  sf::log_ui_assets();
  server.serve_forever();
  scene.shutdown_scenegraph();
  backend->shutdown();
  return 0;
}
