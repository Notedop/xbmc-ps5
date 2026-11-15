/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once

#include <cstdint>
#include <array>
#include <string>
#include <vector>

namespace KODI::PLATFORM::PS5
{
int32_t InitializeAudioOutPS5();

enum class AudioMonitorProbeResult
{
  NOT_QUERIED,
  SUCCESS,
  BINDING_UNAVAILABLE,
  INITIALIZATION_FAILED,
  QUERY_FAILED,
  BUFFER_CORRUPTED,
  INVALID_DATA
};

struct AudioMonitorQueryResult
{
  AudioMonitorProbeResult status{AudioMonitorProbeResult::NOT_QUERIED};
  std::vector<std::array<uint8_t, 8>> records;
  std::string reason{"Native HDMI monitor has not been queried"};
};

AudioMonitorQueryResult QueryAudioMonitorPS5();
AudioMonitorProbeResult ProbeAudioMonitorPS5();
} // namespace KODI::PLATFORM::PS5
