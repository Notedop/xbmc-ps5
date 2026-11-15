/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once

#include "AudioCapabilitiesPS5.h"

namespace KODI::PLATFORM::PS5
{
HdmiAudioCapabilities QueryAudioEdidPS5();
using HdmiConnectionCounters = std::array<uint32_t, 2>;
std::optional<HdmiConnectionCounters> QueryHdmiConnectionCountersPS5();
}
