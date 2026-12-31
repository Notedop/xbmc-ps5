/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "AudioMonitorPS5.h"

#include "platform/ps5/sce/SceAudioOut.h"
#include "utils/log.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <mutex>

namespace KODI::PLATFORM::PS5
{
namespace
{
constexpr std::size_t MONITOR_SIZE = 0x180;
constexpr std::size_t GUARD_SIZE = 64;
constexpr uint8_t GUARD_BYTE = 0xa5;

struct alignas(64) MonitorBuffer
{
  std::array<uint8_t, GUARD_SIZE> before;
  std::array<uint8_t, MONITOR_SIZE> data{};
  std::array<uint8_t, GUARD_SIZE> after;
};

static_assert(offsetof(MonitorBuffer, data) == GUARD_SIZE);
static_assert(offsetof(MonitorBuffer, after) == GUARD_SIZE + MONITOR_SIZE);
} // namespace

int32_t InitializeAudioOutPS5()
{
  // Share initialization with the PCM sink; a failed attempt remains retryable.
  static std::mutex mutex;
  static bool initialized = false;
  std::lock_guard lock(mutex);
  if (initialized)
    return 0;
  const int32_t result = sceAudioOutInit();
  initialized = result == 0;
  return result;
}

AudioMonitorQueryResult QueryAudioMonitorPS5()
{
  CLog::Log(LOGDEBUG, "PS5 audio monitor: starting read-only Kodi-context probe; "
                    "no audio ports or output-mode changes");
  auto volatile query = &sceAudioOutSysGetHdmiMonitorInfo;
  if (!query)
  {
    CLog::Log(LOGERROR, "PS5 audio monitor: native monitor import is not bound; query not issued");
    return {AudioMonitorProbeResult::BINDING_UNAVAILABLE, {}, "Native monitor import is not bound"};
  }
  const int32_t initialization = InitializeAudioOutPS5();
  if (initialization != 0)
  {
    CLog::Log(LOGERROR, "PS5 audio monitor: initialization failed ({:#x}); query not issued",
              static_cast<uint32_t>(initialization));
    return {AudioMonitorProbeResult::INITIALIZATION_FAILED, {}, "AudioOut initialization failed"};
  }

  MonitorBuffer buffer;
  buffer.before.fill(GUARD_BYTE);
  buffer.after.fill(GUARD_BYTE);
  CLog::Log(LOGDEBUG, "PS5 audio monitor: BEGIN SysGetHdmiMonitorInfo, selector 1, size {:#x}",
            MONITOR_SIZE);
  const int32_t result = query(1, buffer.data.data(), MONITOR_SIZE);
  CLog::Log(result == 0 ? LOGDEBUG : LOGERROR, "PS5 audio monitor: END query ({:#x})",
            static_cast<uint32_t>(result));
  const auto intact = [](uint8_t value) { return value == GUARD_BYTE; };
  if (!std::ranges::all_of(buffer.before, intact) || !std::ranges::all_of(buffer.after, intact))
  {
    CLog::Log(LOGERROR, "PS5 audio monitor: buffer guard changed; native ABI is not qualified");
    return {AudioMonitorProbeResult::BUFFER_CORRUPTED, {}, "Native monitor buffer guard changed"};
  }
  if (result != 0)
    return {AudioMonitorProbeResult::QUERY_FAILED, {}, "Native HDMI monitor query failed"};

  // Firmware's conversion uses the lower 16 bits and at most 16 eight-byte records.
  const uint16_t count = static_cast<uint16_t>(buffer.data[0x94]) |
                         (static_cast<uint16_t>(buffer.data[0x95]) << 8);
  if (count > 16)
  {
    CLog::Log(LOGERROR, "PS5 audio monitor: descriptor count {} exceeds verified capacity 16",
              count);
    return {AudioMonitorProbeResult::INVALID_DATA, {}, "Native monitor descriptor count is invalid"};
  }
  CLog::Log(LOGDEBUG, "PS5 audio monitor: guards intact; {} opaque audio records; "
                    "monitor identity is omitted",
            count);
  AudioMonitorQueryResult monitor;
  monitor.status = AudioMonitorProbeResult::SUCCESS;
  monitor.reason = "Native monitor query succeeded; receiver codec interpretation is pending";
  for (std::size_t index = 0; index < count; ++index)
  {
    const std::size_t offset = 0x98 + index * 8;
    std::array<uint8_t, 8> record;
    std::copy_n(buffer.data.begin() + offset, record.size(), record.begin());
    monitor.records.push_back(record);
    CLog::Log(LOGDEBUG, "PS5 audio monitor: record {}: "
                      "{:02x} {:02x} {:02x} {:02x} {:02x} {:02x} {:02x} {:02x}",
              index, buffer.data[offset], buffer.data[offset + 1], buffer.data[offset + 2],
              buffer.data[offset + 3], buffer.data[offset + 4], buffer.data[offset + 5],
              buffer.data[offset + 6], buffer.data[offset + 7]);
  }
  CLog::Log(LOGDEBUG, "PS5 audio monitor: DONE; title-context query succeeded; "
                    "receiver codec support and bitstream delivery remain unverified");
  return monitor;
}

AudioMonitorProbeResult ProbeAudioMonitorPS5()
{
  return QueryAudioMonitorPS5().status;
}
} // namespace KODI::PLATFORM::PS5
