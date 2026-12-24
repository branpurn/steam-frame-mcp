#include "sf_vr.hpp"

#include "scenegraph.hpp"

namespace sf {

std::unique_ptr<VrBackend> make_openvr_backend() { return make_mock_backend(); }

IVRMailbox* openvr_mailbox_interface() { return nullptr; }

}  // namespace sf
