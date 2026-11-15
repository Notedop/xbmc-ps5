/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "AudioNativeStreamPS5.h"

#include "AudioMonitorPS5.h"
#include "platform/ps5/sce/SceAudioOut.h"
#include "utils/log.h"

#include <algorithm>
#include <cstring>
#include <system_error>
#include <utility>

namespace KODI::PLATFORM::PS5
{
namespace
{
std::atomic<bool> nativeStreamOwned{false};
}

CNativeAudioStreamPS5::CNativeAudioStreamPS5(std::function<void()> onFatal,
                                           std::chrono::milliseconds callBudget)
  : m_onFatal(std::move(onFatal)), m_callBudget(callBudget)
{
}

CNativeAudioStreamPS5::~CNativeAudioStreamPS5()
{
  Close();
  {
    std::lock_guard lock(m_mutex);
    m_stopping = true;
  }
  m_event.notify_one();
  if (m_watchdog.joinable())
    m_watchdog.join();
}

void CNativeAudioStreamPS5::Fail(const char* operation, int32_t result)
{
  if (!m_failed.exchange(true))
  {
    CLog::Log(LOGERROR,
              "PS5 native audio stream: {} failed ({:#x}); title exit required; no sink fallback",
              operation, static_cast<uint32_t>(result));
    m_onFatal();
  }
}

void CNativeAudioStreamPS5::Abort()
{
  Fail("external deadline", -1);
}

void CNativeAudioStreamPS5::Watchdog()
{
  std::unique_lock lock(m_mutex);
  while (!m_stopping)
  {
    if (!m_deadline)
    {
      m_event.wait(lock, [this] { return m_stopping || m_deadline.has_value(); });
      continue;
    }
    const auto deadline = *m_deadline;
    if (m_event.wait_until(lock, deadline,
                          [this, deadline] { return m_stopping || m_deadline != deadline; }))
      continue;
    lock.unlock();
    Fail("native call deadline", -1);
    return;
  }
}

bool CNativeAudioStreamPS5::Call(const char* operation,
                                const std::function<int32_t()>& call,
                                bool nonnegative)
{
  if (m_failed)
    return false;
  {
    std::lock_guard lock(m_mutex);
    m_deadline = std::chrono::steady_clock::now() + m_callBudget;
  }
  m_event.notify_one();
  const int32_t result = call();
  bool expired;
  {
    std::lock_guard lock(m_mutex);
    expired = std::chrono::steady_clock::now() >= *m_deadline;
    m_deadline.reset();
  }
  m_event.notify_one();
  if (expired || (nonnegative ? result < 0 : result != 0))
  {
    Fail(expired ? "native call deadline" : operation, result);
    return false;
  }
  return !m_failed;
}

bool CNativeAudioStreamPS5::Open(uint32_t mode)
{
  if (m_failed || !Close())
    return false;
  const auto format = GetNativeAudioStreamFormatPS5(mode);
  if (!format || !m_onFatal || m_callBudget <= std::chrono::milliseconds::zero())
  {
    CLog::Log(LOGERROR, "PS5 native audio stream: invalid mode or missing deadline/exit contract");
    return false;
  }
  if (!m_watchdog.joinable())
  {
    try
    {
      m_watchdog = std::thread(&CNativeAudioStreamPS5::Watchdog, this);
    }
    catch (const std::system_error& error)
    {
      CLog::Log(LOGERROR, "PS5 native audio stream: watchdog creation failed: {}", error.what());
      return false;
    }
  }
  if (nativeStreamOwned.exchange(true))
  {
    CLog::Log(LOGERROR, "PS5 native audio stream: another stream owns the output request");
    return false;
  }
  m_ownsPort = true;
  // Initialization and open cannot have installed an AV request. Failures here
  // still terminate conservatively because timeout/open ownership is uncertain.
  if (!Call("AudioOut initialization", [] { return InitializeAudioOutPS5(); }, true))
    return false;
  int32_t handle = -1;
  if (!Call("native open", [&] {
        handle = sceAudioOutSysOpen(AUDIO_OUT_USER_ID_SYSTEM, mode);
        return handle > 0 ? 0 : handle == 0 ? -1 : handle;
      }))
    return false;
  m_handle = handle;
  if (!Call("output configure",
            [mode] { return sceAudioOutSysConfigureOutput(1, 0, mode, 0xff, nullptr); }))
    return false;
  m_format = format;
  m_buffered = 0;
  m_lastOutput = {};
  m_pending = false;
  return true;
}

bool CNativeAudioStreamPS5::Output()
{
  if (!Call("output", [this] { return sceAudioOutOutput(m_handle, m_grain.data()); }, true))
    return false;
  // Firmware 9.40's native format-8/9 path copies into its internal ring
  // before publishing. The same aligned grain can therefore be reused.
  m_buffered = 0;
  m_lastOutput = std::chrono::steady_clock::now();
  m_pending = true;
  return true;
}

bool CNativeAudioStreamPS5::Write(std::span<const uint8_t> carrier)
{
  if (m_failed || m_handle <= 0 || !m_format)
  {
    CLog::Log(LOGERROR, "PS5 native audio stream: write without a healthy configured port");
    return false;
  }
  if (carrier.size() % m_format->FrameBytes() != 0)
  {
    CLog::Log(LOGERROR, "PS5 native audio stream: carrier is not frame aligned");
    return false;
  }
  while (!carrier.empty())
  {
    const std::size_t count = std::min(m_format->GrainBytes() - m_buffered, carrier.size());
    std::memcpy(m_grain.data() + m_buffered, carrier.data(), count);
    m_buffered += count;
    carrier = carrier.subspan(count);
    if (m_buffered == m_format->GrainBytes() && !Output())
      return false;
  }
  return true;
}

bool CNativeAudioStreamPS5::WritePcm(std::span<const uint8_t> samples)
{
  if (m_failed || m_handle <= 0 || !m_format || !m_format->outputChannels)
  {
    CLog::Log(LOGERROR, "PS5 native audio stream: PCM write without a healthy PCM port");
    return false;
  }
  const unsigned int inputBytes = m_format->outputChannels * m_format->sampleBytes;
  if (samples.size() % inputBytes)
  {
    CLog::Log(LOGERROR, "PS5 native audio stream: PCM payload is not frame aligned");
    return false;
  }
  if (inputBytes == m_format->FrameBytes())
    return Write(samples);
  while (!samples.empty())
  {
    // Slot padding only; AE has already downmixed/remapped to the six output speakers.
    std::memcpy(m_grain.data() + m_buffered, samples.data(), inputBytes);
    std::fill_n(m_grain.data() + m_buffered + inputBytes,
                m_format->FrameBytes() - inputBytes, 0);
    m_buffered += m_format->FrameBytes();
    samples = samples.subspan(inputBytes);
    if (m_buffered == m_format->GrainBytes() && !Output())
      return false;
  }
  return true;
}

bool CNativeAudioStreamPS5::Drain()
{
  if (m_failed)
    return false;
  if (m_handle <= 0 || !m_format || (!m_buffered && !m_pending))
    return true;
  if (m_buffered)
  {
    std::fill(m_grain.begin() + m_buffered, m_grain.end(), 0);
    if (!Output())
      return false;
  }
  // A null Output only waits for capacity. Push a full ring of carrier silence
  // through the event-paced queue first, so no earlier carrier remains in it.
  m_grain.fill(0);
  for (unsigned int index = 0; index < QUEUE_DEPTH; ++index)
  {
    if (!Output())
      return false;
  }
  if (!Call("drain", [this] { return sceAudioOutOutput(m_handle, nullptr); }, true))
    return false;
  m_pending = false;
  m_lastOutput = {};
  return true;
}

bool CNativeAudioStreamPS5::Flush()
{
  if (m_failed || !m_format)
    return false;
  const uint32_t mode = m_format->mode;
  // A discontinuity must discard the partial grain and queued old carrier,
  // rather than padding it or joining it to the next seek/stream.
  return Close() && Open(mode);
}

bool CNativeAudioStreamPS5::Close()
{
  if (m_failed)
    return false;
  if (m_handle > 0)
  {
    if (!Call("output reset", [] {
          return sceAudioOutSysConfigureOutput(1, 0, 0xff, 0xff, nullptr);
        }) ||
        !Call("native close", [this] { return sceAudioOutSysClose(m_handle); }))
      return false;
  }
  m_handle = -1;
  m_format.reset();
  m_buffered = 0;
  m_lastOutput = {};
  m_pending = false;
  if (m_ownsPort)
  {
    m_ownsPort = false;
    nativeStreamOwned = false;
  }
  return true;
}

double CNativeAudioStreamPS5::GetDelay() const
{
  if (!m_format || m_failed)
    return 0.0;
  double queued = 0.0;
  if (m_lastOutput.time_since_epoch().count())
  {
    const double elapsed =
        std::chrono::duration<double>(std::chrono::steady_clock::now() - m_lastOutput).count();
    // Conservative queue bound, not a hardware presentation timestamp.
    queued = std::max(0.0, QUEUE_DEPTH * m_format->GrainSeconds() - elapsed);
  }
  return queued + static_cast<double>(m_buffered) /
                      (m_format->sampleRate * m_format->FrameBytes());
}

double CNativeAudioStreamPS5::GetCacheTotal() const
{
  return m_format ? (QUEUE_DEPTH + 1) * m_format->GrainSeconds() : 0.0;
}
} // namespace KODI::PLATFORM::PS5
