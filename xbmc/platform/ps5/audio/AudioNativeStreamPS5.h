/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once

#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <mutex>
#include <optional>
#include <span>
#include <thread>

namespace KODI::PLATFORM::PS5
{
struct NativeAudioStreamFormat
{
  uint32_t mode;
  unsigned int sampleRate;
  unsigned int channels;
  unsigned int grainFrames;
  bool qualified; // Native API/carrier integration, not receiver-delivery acceptance.
  unsigned int sampleBytes{sizeof(int16_t)};
  unsigned int outputChannels{0}; // Zero for IEC; PCM may use fewer channels than input slots.

  constexpr unsigned int FrameBytes() const { return channels * sampleBytes; }
  constexpr unsigned int GrainBytes() const { return grainFrames * FrameBytes(); }
  constexpr double GrainSeconds() const { return static_cast<double>(grainFrames) / sampleRate; }
};

// Logical IEC carrier rates, not SysOpen's aggregate HBR transport rate.
constexpr std::optional<NativeAudioStreamFormat> GetNativeAudioStreamFormatPS5(uint32_t mode)
{
  switch (mode)
  {
    case 0:
      return NativeAudioStreamFormat{mode, 48000, 2, 256, true};
    case 2:
      return NativeAudioStreamFormat{mode, 48000, 2, 256, true};
    case 3:
      return NativeAudioStreamFormat{mode, 192000, 2, 1024, true};
    case 5:
      return NativeAudioStreamFormat{mode, 192000, 8, 1024, true};
    case 6:
      return NativeAudioStreamFormat{mode, 192000, 2, 1024, true};
    case 7:
      return NativeAudioStreamFormat{mode, 192000, 8, 1024, true};
    default:
      break;
  }
  // Use the canonical input parameters (1/14 for stereo, 2/13 for multichannel).
  // Parameters 6/12 are not assumed to be interchangeable layout aliases.
  constexpr std::array rates{44100u, 48000u, 88200u, 96000u, 176400u, 192000u};
  for (unsigned int index = 0; index < rates.size(); ++index)
  {
    const unsigned int base = 11 + index * 8;
    if (mode >= base && mode < base + 6)
    {
      const unsigned int variant = mode - base;
      const unsigned int outputs = variant < 2 ? 2 : variant < 4 ? 6 : 8;
      return NativeAudioStreamFormat{mode, rates[index], outputs == 2 ? 2u : 8u,
                                     256u << (index / 2), true,
                                     variant % 2 ? 4u : 2u, outputs};
    }
  }
  return std::nullopt;
}

// Single sink-thread owner. The fatal hook must terminate the title: after an
// uncertain native failure no other sink may take over the same HDMI output.
class CNativeAudioStreamPS5
{
public:
  explicit CNativeAudioStreamPS5(
      std::function<void()> onFatal,
      std::chrono::milliseconds callBudget = std::chrono::seconds(90));
  ~CNativeAudioStreamPS5();
  CNativeAudioStreamPS5(const CNativeAudioStreamPS5&) = delete;
  CNativeAudioStreamPS5& operator=(const CNativeAudioStreamPS5&) = delete;

  bool Open(uint32_t mode);
  bool Write(std::span<const uint8_t> carrier);
  bool WritePcm(std::span<const uint8_t> samples);
  bool Drain();
  bool Flush();
  bool Close();
  void Abort();
  double GetDelay() const;
  double GetCacheTotal() const;

private:
  bool Call(const char* operation, const std::function<int32_t()>& call, bool nonnegative = false);
  bool Output();
  void Fail(const char* operation, int32_t result);
  void Watchdog();

  static constexpr unsigned int QUEUE_DEPTH = 3;
  const std::function<void()> m_onFatal;
  const std::chrono::milliseconds m_callBudget;
  std::thread m_watchdog;
  std::mutex m_mutex;
  std::condition_variable m_event;
  std::optional<std::chrono::steady_clock::time_point> m_deadline;
  bool m_stopping{false};
  std::atomic<bool> m_failed{false};
  bool m_ownsPort{false};
  int32_t m_handle{-1};
  std::optional<NativeAudioStreamFormat> m_format;
  alignas(64) std::array<uint8_t, 32768> m_grain{};
  std::size_t m_buffered{0};
  std::chrono::steady_clock::time_point m_lastOutput{};
  bool m_pending{false};
};
} // namespace KODI::PLATFORM::PS5
