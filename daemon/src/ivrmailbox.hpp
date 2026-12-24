#pragma once

// Hardware-verified SteamVR 2.19.7 IVRMailbox_002 contract (vrclient.so CVRMailboxClient).
// Exact C++ vtable: 4 virtual methods, NO virtual destructor. Do not reorder or add slots.
// Request with vr::VR_GetGenericInterface("IVRMailbox_002", &err).

#include <cstdint>

namespace sf {

constexpr const char* kIVRMailboxVersion = "IVRMailbox_002";

// Return codes observed on SteamVR 2.19.7 / Steam Frame.
constexpr int kMailboxOk = 0;
constexpr int kMailboxNoMessage = 1;
constexpr int kMailboxBadParam = 2;
constexpr int kMailboxInvalidHandle = 3;
constexpr int kMailboxNullPtr = 4;
constexpr int kMailboxIpcFailure = 6;

class IVRMailbox {
 public:
  // resolvedNameOut may be nullptr with len = 0; if non-null, len must be > 84.
  virtual int RegisterMailbox(const char* name, uint64_t* handleOut, char* resolvedNameOut,
                              uint32_t len) = 0;
  virtual int UnregisterMailbox(uint64_t handle) = 0;
  virtual int SendMessage(uint64_t senderHandle, const char* destMailbox,
                          const char* payload) = 0;
  virtual int GetNextMessage(uint64_t handle, char* buf, uint32_t bufLen, uint32_t* sizeOut) = 0;
};

}  // namespace sf
