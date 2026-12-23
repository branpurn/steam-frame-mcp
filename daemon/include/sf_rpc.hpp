#pragma once

#include "sf_json.hpp"
#include "sf_scene.hpp"

#include <atomic>
#include <string>

namespace sf {

class RpcServer {
 public:
  RpcServer(Scene* scene, std::string socket_path);
  ~RpcServer();

  bool start(std::string* error);
  void serve_forever();
  void request_stop();
  const std::string& socket_path() const { return socket_path_; }

  Json dispatch(const Json& request);

 private:
  void handle_client(int fd);

  Scene* scene_;
  std::string socket_path_;
  int listen_fd_ = -1;
  std::atomic<bool> running_{false};
};

std::string default_socket_path();

}  // namespace sf
