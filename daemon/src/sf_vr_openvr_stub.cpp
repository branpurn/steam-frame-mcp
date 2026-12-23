#include "sf_vr.hpp"

namespace sf {

std::unique_ptr<VrBackend> make_openvr_backend() { return make_mock_backend(); }

}  // namespace sf
