/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once

#include "AudioCapabilitiesPS5.h"
#include "AudioMonitorPS5.h"

#include <condition_variable>
#include <functional>
#include <mutex>
#include <optional>
#include <thread>

namespace KODI::PLATFORM::PS5
{
struct AudioServiceSnapshot
{
  AudioCapabilitySnapshot capabilities;
  AudioMonitorQueryResult monitor;
  std::optional<AudioMonitorQueryResult> lastSuccessfulMonitor;
};

class CAudioCapabilityServicePS5
{
public:
  explicit CAudioCapabilityServicePS5(std::function<void()> onChanged = {},
                                     std::function<void()> onRefreshed = {});
  ~CAudioCapabilityServicePS5();
  bool Start();
  void Stop();
  bool RequestRefresh();
  bool ConnectionChanged();
  AudioServiceSnapshot Snapshot() const;
  AudioCapabilitySettingResult SetPolicy(AudioCodec codec, AudioCodecPolicy policy);
  AudioCapabilitySettingResult SetPolicies(
      const std::array<AudioCodecPolicy, AUDIO_CODEC_COUNT>& policies);
  AudioPolicyDecision EvaluatePolicy(AudioCodec codec,
                                     bool globalPassthrough,
                                     bool sourceEligible) const;

private:
  void NotifyChanged();
  void Process();

  mutable std::mutex m_mutex;
  std::mutex m_stopMutex;
  std::mutex m_notificationMutex;
  std::condition_variable m_event;
  std::thread m_worker;
  bool m_started{false};
  bool m_stopping{false};
  bool m_pending{false};
  bool m_reconfigurePending{false};
  const std::function<void()> m_onChanged;
  const std::function<void()> m_onRefreshed;
  AudioCapabilityRefresh m_request{};
  CAudioCapabilityStatePS5 m_state;
  AudioMonitorQueryResult m_monitor;
  std::optional<AudioMonitorQueryResult> m_lastSuccessfulMonitor;
};
} // namespace KODI::PLATFORM::PS5
