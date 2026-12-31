/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once

#include "utils/log.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <locale>
#include <sstream>
#include <string>
#include <type_traits>

namespace KODI::PLATFORM::PS5
{
// One audio-time window per report, driven by arriving samples, with no audio retained.
class CPcmChannelDiagnosticsPS5
{
public:
  explicit CPcmChannelDiagnosticsPS5(const char* stage) : m_stage(stage) {}

  void Configure(unsigned int rate,
                 unsigned int channels,
                 const std::string& layout,
                 const std::string& context)
  {
    if (rate == m_rate && channels == m_configuredChannels && layout == m_layout &&
        context == m_context)
      return;
    Finish();
    m_rate = rate;
    m_configuredChannels = channels;
    m_layout = layout;
    m_context = context;
    if (rate == 0 || channels == 0 || channels > m_energy.size())
    {
      CLog::Log(LOGWARNING, "PS5 PCM diagnostic: stage={} unsupported rate={} channels={}",
                m_stage, rate, channels);
      return;
    }
    m_channels = channels;
  }

  template<typename T>
  void Add(const uint8_t* const* data, unsigned int frames, bool planar)
  {
    if (m_channels == 0)
      return;
    constexpr double scale = std::is_floating_point_v<T>
                                 ? 1.0
                                 : 1.0 / (static_cast<double>(std::numeric_limits<T>::max()) + 1.0);
    for (unsigned int frame = 0; frame < frames; ++frame)
    {
      for (unsigned int channel = 0; channel < m_channels; ++channel)
      {
        T value;
        const auto* sample = planar ? data[channel] + frame * sizeof(T)
                                    : data[0] + (frame * m_channels + channel) * sizeof(T);
        std::memcpy(&value, sample, sizeof(value));
        const double normalized = [&] {
          if constexpr (std::is_same_v<T, uint8_t>)
            return (static_cast<double>(value) - 128.0) / 128.0;
          else
            return static_cast<double>(value) * scale;
        }();
        if (std::isfinite(normalized))
        {
          m_energy[channel] += normalized * normalized;
          m_peak[channel] = std::max(m_peak[channel], std::abs(normalized));
        }
        else
          ++m_nonfinite[channel];
      }
      if (++m_frames == m_rate)
        Report();
    }
  }

  void Finish()
  {
    if (m_frames)
      Report();
    m_rate = 0;
    m_configuredChannels = 0;
    m_channels = 0;
    m_totalFrames = 0;
  }

private:
  void Report()
  {
    std::ostringstream rms, peak, invalid;
    rms.imbue(std::locale::classic());
    peak.imbue(std::locale::classic());
    rms << std::scientific;
    peak << std::scientific;
    for (unsigned int channel = 0; channel < m_channels; ++channel)
    {
      if (channel)
      {
        rms << ',';
        peak << ',';
        invalid << ',';
      }
      const auto finite = m_frames - m_nonfinite[channel];
      rms << (finite ? std::sqrt(m_energy[channel] / finite) : 0.0);
      peak << m_peak[channel];
      invalid << m_nonfinite[channel];
    }
    CLog::Log(LOGDEBUG,
              "PS5 PCM diagnostic: stage={} context={} rate={} start_frame={} frames={} "
              "layout={} rms=[{}] peak=[{}] nonfinite=[{}]",
              m_stage, m_context, m_rate, m_totalFrames, m_frames, m_layout, rms.str(), peak.str(),
              invalid.str());
    m_totalFrames += m_frames;
    m_frames = 0;
    m_energy.fill(0.0);
    m_peak.fill(0.0);
    m_nonfinite.fill(0);
  }

  const char* m_stage;
  std::string m_context;
  std::string m_layout;
  unsigned int m_rate{0};
  unsigned int m_configuredChannels{0};
  unsigned int m_channels{0};
  unsigned int m_frames{0};
  uint64_t m_totalFrames{0};
  std::array<double, 8> m_energy{};
  std::array<double, 8> m_peak{};
  std::array<unsigned int, 8> m_nonfinite{};
};
} // namespace KODI::PLATFORM::PS5
