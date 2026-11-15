/*
 *  Copyright (C) 2026 Team Kodi
 *  This file is part of Kodi - https://kodi.tv
 *
 *  SPDX-License-Identifier: GPL-2.0-or-later
 *  See LICENSES/README.md for more information.
 */

#pragma once

#include "platform/posix/PlatformPosix.h"

#include <memory>
#include <mutex>

namespace KODI::PLATFORM::PS5
{
class CAudioCapabilityServicePS5;
class CAudioSettingsPS5;
enum class AudioCodec;
struct AudioPolicyDecision;
struct HdmiAudioCapabilities;
}

class CPlatformPS5 : public CPlatformPosix
{
public:
  CPlatformPS5();
  ~CPlatformPS5() override;

  bool InitStageOne() override;
  bool InitStageThree() override;
  void DeinitStageThree() override;
  unsigned int GetPcmChannelLimit() const;
  KODI::PLATFORM::PS5::HdmiAudioCapabilities GetAudioCapabilities() const;
  KODI::PLATFORM::PS5::AudioPolicyDecision GetAudioPolicyDecision(
      KODI::PLATFORM::PS5::AudioCodec codec,
      bool globalPassthrough,
      bool sourceEligible) const;

private:
  mutable std::mutex m_audioMutex;
  std::unique_ptr<KODI::PLATFORM::PS5::CAudioCapabilityServicePS5> m_audioCapabilities;
  std::unique_ptr<KODI::PLATFORM::PS5::CAudioSettingsPS5> m_audioSettings;
};
