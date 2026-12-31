/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "AudioEdidPS5.h"

#include "platform/ps5/sce/SceAvSetting.h"
#include "utils/log.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstring>
#include <mutex>
#include <utility>

namespace KODI::PLATFORM::PS5
{
namespace
{
constexpr std::size_t EDID_SIZE = 0x201;
constexpr std::size_t GUARD_SIZE = 64;
constexpr uint8_t GUARD_BYTE = 0xa5;
std::mutex avSettingMutex;
bool avSettingInitialized = false;

template<std::size_t Size>
struct alignas(64) AvSettingBuffer
{
  std::array<uint8_t, GUARD_SIZE> before;
  std::array<uint8_t, Size> data{};
  std::array<uint8_t, GUARD_SIZE> after;

  AvSettingBuffer()
  {
    before.fill(GUARD_BYTE);
    after.fill(GUARD_BYTE);
  }

  bool Intact() const
  {
    const auto intact = [](uint8_t value) { return value == GUARD_BYTE; };
    return std::ranges::all_of(before, intact) && std::ranges::all_of(after, intact);
  }
};

using RawEdidBuffer = AvSettingBuffer<EDID_SIZE>;
using ConnectionBuffer = AvSettingBuffer<sizeof(HdmiConnectionCounters)>;
static_assert(sizeof(HdmiConnectionCounters) == 8);
static_assert(offsetof(RawEdidBuffer, data) == GUARD_SIZE);
static_assert(offsetof(RawEdidBuffer, after) == GUARD_SIZE + EDID_SIZE);
static_assert(offsetof(ConnectionBuffer, data) == GUARD_SIZE);
static_assert(offsetof(ConnectionBuffer, after) == GUARD_SIZE + 8);

bool InitializeAvSetting(int32_t (*initialize)())
{
  if (avSettingInitialized)
    return true;
  const int32_t result = initialize();
  if (result != 0)
  {
    CLog::Log(LOGERROR, "PS5 audio AvSetting: initialization failed ({:#x})",
              static_cast<uint32_t>(result));
    return false;
  }
  avSettingInitialized = true;
  return true;
}

HdmiAudioCapabilities Failed(std::string reason)
{
  CLog::Log(LOGERROR, "PS5 audio EDID: {}", reason);
  HdmiAudioCapabilities result;
  result.reason = std::move(reason);
  return result;
}
} // namespace

HdmiAudioCapabilities QueryAudioEdidPS5()
{
  auto volatile initialize = &sceAvSettingInit;
  auto volatile query = &sceAvSettingGetHdmiRawEdid;
  if (!initialize || !query)
    return Failed("Native AvSetting imports are not bound; EDID query not issued");

  // Firmware 9.40 owns this client for the process; its Term export cannot release it.
  std::lock_guard lock(avSettingMutex);
  if (!InitializeAvSetting(initialize))
    return Failed("AvSetting initialization failed; EDID query not issued");

  RawEdidBuffer buffer;
  CLog::Log(LOGDEBUG, "PS5 audio EDID: BEGIN read-only raw query, size {:#x}", EDID_SIZE);
  const int32_t result = query(buffer.data.data());
  CLog::Log(result == 0 ? LOGDEBUG : LOGERROR, "PS5 audio EDID: END query ({:#x})",
            static_cast<uint32_t>(result));
  if (!buffer.Intact())
    return Failed("Native EDID buffer guard changed; ABI is not qualified");
  if (result != 0)
    return Failed("Native raw EDID query failed");

  CLog::Log(LOGDEBUG, "PS5 audio EDID: returned count {}; bytes at payload offset 1: "
                      "{:02x} {:02x} {:02x} {:02x} {:02x} {:02x} {:02x} {:02x}",
            buffer.data[0], buffer.data[1], buffer.data[2], buffer.data[3], buffer.data[4],
            buffer.data[5], buffer.data[6], buffer.data[7], buffer.data[8]);
  constexpr std::array<uint8_t, 8> header{0, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0};
  const auto match = std::ranges::search(buffer.data, header);
  if (match.empty())
    CLog::Log(LOGDEBUG, "PS5 audio EDID: no standard header in returned {:#x}-byte envelope",
              EDID_SIZE);
  else
    CLog::Log(LOGDEBUG, "PS5 audio EDID: first standard header at envelope offset {:#x}; "
                        "expected 0x1; diagnostic only, parsing offset unchanged",
              match.begin() - buffer.data.begin());
  for (std::size_t index = 0; index < std::min<std::size_t>(buffer.data[0], 4); ++index)
  {
    const auto block = std::span(buffer.data).subspan(1 + index * 128, 128);
    unsigned int checksum = 0;
    for (const uint8_t byte : block)
      checksum += byte;
    CLog::Log(LOGDEBUG, "PS5 audio EDID: native block {}: checksum remainder {:#04x}, "
                        "stored checksum {:02x}",
              index, checksum & 0xff, block.back());
  }

  auto capabilities = ParseAvSettingEdidAudioCapabilities(buffer.data);
  if (!capabilities.valid)
    CLog::Log(LOGERROR, "PS5 audio EDID: {}", capabilities.reason);
  else
  {
    if (buffer.data[1] == 0x01)
      CLog::Log(LOGDEBUG, "PS5 audio EDID: native checksum validated; capability marker 0x01 "
                          "and base checksum decoded to standard EDID");
    CLog::Log(LOGDEBUG, "PS5 audio EDID: validated {} returned blocks, {} audio descriptors; "
                      "monitor identity omitted; native bitstream remains unverified",
              buffer.data[0], capabilities.descriptors.size());
  }
  return capabilities;
}

std::optional<HdmiConnectionCounters> QueryHdmiConnectionCountersPS5()
{
  auto volatile initialize = &sceAvSettingInit;
  auto volatile query = &sceAvSettingGetHdmiConnectDisconnectNum;
  if (!initialize || !query)
  {
    CLog::Log(LOGERROR, "PS5 audio HDMI watcher: native AvSetting imports are not bound");
    return std::nullopt;
  }
  std::lock_guard lock(avSettingMutex);
  if (!InitializeAvSetting(initialize))
    return std::nullopt;
  ConnectionBuffer buffer;
  // A nonzero second argument clears shared counters; observation must never do that.
  const int32_t result = query(buffer.data.data(), 0);
  if (!buffer.Intact())
  {
    CLog::Log(LOGERROR, "PS5 audio HDMI watcher: native counter buffer guard changed");
    return std::nullopt;
  }
  if (result != 0)
  {
    CLog::Log(LOGERROR, "PS5 audio HDMI watcher: counter query failed ({:#x})",
              static_cast<uint32_t>(result));
    return std::nullopt;
  }
  HdmiConnectionCounters counters;
  std::memcpy(counters.data(), buffer.data.data(), sizeof(counters));
  return counters;
}

} // namespace KODI::PLATFORM::PS5
