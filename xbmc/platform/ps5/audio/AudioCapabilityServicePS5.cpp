/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "AudioCapabilityServicePS5.h"

#include "AudioEdidPS5.h"
#include "AudioNativeStreamPS5.h"
#include "utils/log.h"

#include <algorithm>
#include <chrono>
#include <system_error>
#include <utility>

namespace KODI::PLATFORM::PS5
{
CAudioCapabilityServicePS5::CAudioCapabilityServicePS5(std::function<void()> onChanged)
  : m_onChanged(std::move(onChanged))
{
  constexpr std::array modes{
      std::pair{AudioCodec::AC3, 0u}, std::pair{AudioCodec::EAC3, 3u},
      std::pair{AudioCodec::DTS, 2u}, std::pair{AudioCodec::TRUEHD, 5u},
      std::pair{AudioCodec::DTSHD, 6u}, std::pair{AudioCodec::DTSHD, 7u}};
  for (const auto& [codec, mode] : modes)
  {
    const auto format = GetNativeAudioStreamFormatPS5(mode);
    if (format && format->qualified)
      m_state.SetNativeSupport(codec, NativeAudioSupport::VERIFIED);
  }
}

CAudioCapabilityServicePS5::~CAudioCapabilityServicePS5()
{
  Stop();
}

bool CAudioCapabilityServicePS5::Start()
{
  std::lock_guard lock(m_mutex);
  if (m_stopping)
  {
    CLog::Log(LOGERROR, "PS5 audio capabilities: cannot restart a stopped service");
    return false;
  }
  if (m_started)
    return true;
  m_request = m_state.BeginRefresh();
  m_pending = true;
  try
  {
    m_worker = std::thread([this] { Process(); });
  }
  catch (const std::system_error& error)
  {
    m_pending = false;
    HdmiAudioCapabilities failed;
    failed.reason = "Could not start the audio capability worker";
    m_state.CompleteRefresh(m_request, std::move(failed));
    CLog::Log(LOGERROR, "PS5 audio capabilities: worker creation failed: {}", error.what());
    return false;
  }
  m_started = true;
  return true;
}

void CAudioCapabilityServicePS5::Stop()
{
  std::lock_guard stopLock(m_stopMutex);
  {
    std::lock_guard lock(m_mutex);
    if (!m_stopping)
    {
      m_stopping = true;
      m_pending = false;
      m_reconfigurePending = false;
      HdmiAudioCapabilities stopped;
      stopped.reason = "Audio capability service stopped";
      m_state.CompleteRefresh(m_state.BeginRefresh(), std::move(stopped));
    }
  }
  m_event.notify_all();
  // Native IPC has no verified cancellation API; keep its owner alive until it returns.
  if (m_worker.joinable())
  {
    CLog::Log(LOGDEBUG, "PS5 audio capabilities: joining worker");
    m_worker.join();
  }
  std::lock_guard notificationLock(m_notificationMutex);
}

bool CAudioCapabilityServicePS5::RequestRefresh()
{
  {
    std::lock_guard lock(m_mutex);
    if (!m_started || m_stopping)
    {
      CLog::Log(LOGERROR, "PS5 audio capabilities: refresh requested while service is inactive");
      return false;
    }
    m_request = m_state.BeginRefresh();
    m_pending = true;
  }
  m_event.notify_one();
  return true;
}

bool CAudioCapabilityServicePS5::ConnectionChanged()
{
  {
    std::lock_guard lock(m_mutex);
    if (!m_started || m_stopping)
    {
      CLog::Log(LOGERROR, "PS5 audio capabilities: connection event while service is inactive");
      return false;
    }
    m_state.InvalidateConnection();
    m_reconfigurePending = true;
    m_monitor = {};
    m_request = m_state.BeginRefresh();
    m_pending = true;
  }
  m_event.notify_one();
  return true;
}

AudioServiceSnapshot CAudioCapabilityServicePS5::Snapshot() const
{
  std::lock_guard lock(m_mutex);
  return {m_state.Snapshot(), m_monitor, m_lastSuccessfulMonitor};
}

AudioCapabilitySettingResult CAudioCapabilityServicePS5::SetPolicy(
    AudioCodec codec, AudioCodecPolicy policy)
{
  AudioCapabilitySettingResult result;
  bool changed = false;
  {
    std::lock_guard lock(m_mutex);
    const auto previous = m_state.Snapshot().policies;
    result = m_state.SetPolicy(codec, policy);
    changed = result == AudioCapabilitySettingResult::APPLIED &&
              previous != m_state.Snapshot().policies && m_started && !m_stopping;
    if (changed)
      m_reconfigurePending = true;
  }
  if (changed)
    NotifyChanged();
  return result;
}

AudioCapabilitySettingResult CAudioCapabilityServicePS5::SetPolicies(
    const std::array<AudioCodecPolicy, AUDIO_CODEC_COUNT>& policies)
{
  bool changed;
  {
    std::lock_guard lock(m_mutex);
    const auto previous = m_state.Snapshot().policies;
    const auto result = m_state.SetPolicies(policies);
    if (result != AudioCapabilitySettingResult::APPLIED)
      return result;
    changed = previous != policies && m_started && !m_stopping;
    if (changed)
      m_reconfigurePending = true;
  }
  if (changed)
    NotifyChanged();
  return AudioCapabilitySettingResult::APPLIED;
}

void CAudioCapabilityServicePS5::NotifyChanged()
{
  std::lock_guard notificationLock(m_notificationMutex);
  {
    std::lock_guard lock(m_mutex);
    if (m_stopping || !m_started || !m_reconfigurePending)
      return;
    m_reconfigurePending = false;
  }
  if (m_onChanged)
    m_onChanged();
}

AudioPolicyDecision CAudioCapabilityServicePS5::EvaluatePolicy(
    AudioCodec codec, bool globalPassthrough, bool sourceEligible) const
{
  const auto index = static_cast<std::size_t>(codec);
  if (index >= AUDIO_CODEC_COUNT)
  {
    CLog::Log(LOGERROR, "PS5 audio capabilities: invalid codec in eligibility query");
    return {false, AudioPolicyReason::INVALID_POLICY};
  }
  std::lock_guard lock(m_mutex);
  const auto snapshot = m_state.Snapshot();
  const auto native = m_started && !m_stopping ? snapshot.native[index]
                                              : NativeAudioSupport::UNAVAILABLE;
  return EvaluateAudioPolicy(snapshot.policies[index], snapshot.detected.codecs[index], native,
                             globalPassthrough, sourceEligible);
}

void CAudioCapabilityServicePS5::Process()
{
  using namespace std::chrono_literals;
  std::optional<HdmiConnectionCounters> lastCounters;
  std::optional<std::chrono::steady_clock::time_point> retryAt;
  auto retryInterval = 2s;
  auto pollInterval = 2s;
  bool counterFailurePending = false;
  unsigned int verifiedPolls = 0;
  std::unique_lock lock(m_mutex);
  while (true)
  {
    const bool requested = m_event.wait_for(
        lock, pollInterval,
        [this] { return m_stopping || m_pending || m_reconfigurePending; });
    if (m_stopping)
      return;
    // Publish the refresh result before asking AudioEngine to reopen the device.
    while (m_reconfigurePending && !m_pending)
    {
      lock.unlock();
      NotifyChanged();
      lock.lock();
      if (m_stopping)
        return;
    }
    if (!requested)
    {
      lock.unlock();
      const auto counters = QueryHdmiConnectionCountersPS5();
      lock.lock();
      if (m_stopping)
        return;
      if (!counters)
      {
        if (lastCounters && !counterFailurePending)
        {
          counterFailurePending = true;
          pollInterval = 2s;
          CLog::Log(LOGWARNING,
                    "PS5 audio HDMI watcher: counter query failed; retaining capabilities "
                    "until the next check");
          continue;
        }

        pollInterval = std::min(pollInterval * 2, 30s);
        if (lastCounters)
        {
          retryAt.reset();
          retryInterval = 2s;
          m_state.InvalidateConnection();
          m_reconfigurePending = true;
          m_monitor = {};
          lastCounters.reset();
          CLog::Log(LOGERROR, "PS5 audio HDMI watcher: observation failed; capabilities invalidated");
        }
        continue;
      }

      counterFailurePending = false;
      pollInterval = 2s;
      if (counters != lastCounters)
      {
        retryAt.reset();
        retryInterval = 2s;
        verifiedPolls = 0;
        m_state.InvalidateConnection();
        m_reconfigurePending = true;
        m_monitor = {};
        lastCounters = counters;
        CLog::Log(LOGINFO, "PS5 audio HDMI watcher: counters changed; refreshing capabilities");
        m_request = m_state.BeginRefresh();
        m_pending = true;
      }
      else if (counters)
      {
        CLog::Log(verifiedPolls++ < 4 ? LOGINFO : LOGDEBUG,
                  "PS5 audio HDMI watcher: poll verified; connection unchanged");
        if (!m_pending && retryAt && std::chrono::steady_clock::now() >= *retryAt)
        {
          CLog::Log(LOGINFO, "PS5 audio HDMI watcher: retrying failed EDID acquisition");
          m_request = m_state.BeginRefresh();
          m_pending = true;
          retryAt.reset();
        }
      }
      continue;
    }
    if (!m_pending)
      continue;
    AudioCapabilityRefresh request = m_request;
    m_pending = false;
    lock.unlock();
    const auto before = QueryHdmiConnectionCountersPS5();
    AudioMonitorQueryResult monitor = QueryAudioMonitorPS5();
    HdmiAudioCapabilities capabilities = QueryAudioEdidPS5();
    const bool rawEdidAcquired = capabilities.valid;
    if (!capabilities.valid && monitor.status == AudioMonitorProbeResult::SUCCESS)
    {
      auto native = ParseNativeAudioMonitorCapabilities(monitor.records);
      if (native.valid)
      {
        native.reason = "Native HDMI audio capabilities; raw EDID unavailable: " +
                        capabilities.reason +
                        (native.reason.empty() ? "" : "; " + native.reason);
        CLog::Log(LOGWARNING, "PS5 audio capabilities: {}", native.reason);
        capabilities = std::move(native);
      }
      else
      {
        capabilities.reason += "; native HDMI interpretation failed: " + native.reason;
        CLog::Log(LOGWARNING, "PS5 audio capabilities: {}", capabilities.reason);
      }
    }
    const auto after = QueryHdmiConnectionCountersPS5();
    lock.lock();
    if (m_stopping)
      return;
    const auto current = m_state.Snapshot();
    if (current.generation != request.generation || current.request != request.request)
      continue;
    pollInterval = before && after ? 2s : std::min(pollInterval * 2, 30s);
    if (!before || !after || before != after)
    {
      const bool countersChanged =
          (before && after && before != after) ||
          (lastCounters &&
           ((before && before != lastCounters) || (after && after != lastCounters)));
      if (!countersChanged && lastCounters && !counterFailurePending)
      {
        counterFailurePending = true;
        m_state.CompleteRefresh(request, current.detected);
        retryAt = std::chrono::steady_clock::now() + retryInterval;
        retryInterval = std::min(retryInterval * 2, 30s);
        pollInterval = 2s;
        CLog::Log(LOGWARNING,
                  "PS5 audio HDMI watcher: counter query failed during acquisition; "
                  "retaining previous capabilities and retrying");
        continue;
      }

      retryAt.reset();
      retryInterval = 2s;
      m_state.InvalidateConnection();
      m_reconfigurePending = true;
      m_monitor = {};
      lastCounters.reset();
      HdmiAudioCapabilities failed;
      failed.reason = before && after ? "HDMI connection changed during capability acquisition"
                                     : "HDMI connection counters are unavailable";
      CLog::Log(LOGERROR, "PS5 audio HDMI watcher: {}", failed.reason);
      m_state.CompleteRefresh(m_state.BeginRefresh(), std::move(failed));
      continue;
    }
    counterFailurePending = false;
    if (lastCounters != after)
    {
      retryAt.reset();
      retryInterval = 2s;
      verifiedPolls = 0;
      if (lastCounters)
      {
        m_state.InvalidateConnection();
        m_reconfigurePending = true;
        request = m_state.BeginRefresh();
      }
      CLog::Log(LOGINFO, "PS5 audio HDMI watcher: read-only counters validated ({}, {})",
                (*after)[0], (*after)[1]);
      lastCounters = after;
    }
    const bool acquired = capabilities.valid;
    if (m_state.CompleteRefresh(request, std::move(capabilities)) == AudioCapabilityUpdate::STALE)
      continue;
    const auto published = m_state.Snapshot();
    if (current.detected.valid != published.detected.valid ||
        current.detected.codecs != published.detected.codecs ||
        current.detected.descriptors != published.detected.descriptors)
      m_reconfigurePending = true;
    if (acquired && rawEdidAcquired)
    {
      retryAt.reset();
      retryInterval = 2s;
    }
    else
    {
      retryAt = std::chrono::steady_clock::now() + retryInterval;
      retryInterval = std::min(retryInterval * 2, 30s);
    }
    m_monitor = std::move(monitor);
    if (m_monitor.status == AudioMonitorProbeResult::SUCCESS)
      m_lastSuccessfulMonitor = m_monitor;
  }
}
} // namespace KODI::PLATFORM::PS5
