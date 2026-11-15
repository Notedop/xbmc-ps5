/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once

#include "AudioCapabilitiesPS5.h"
#include "AudioNativeStreamPS5.h"
#include "cores/AudioEngine/Utils/AEAudioFormat.h"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <optional>
#include <vector>

namespace KODI::PLATFORM::PS5
{
struct NativeAudioStreamSelection
{
  AudioCodec codec;
  NativeAudioStreamFormat carrier;
};

inline std::optional<NativeAudioStreamSelection> SelectNativeAudioStreamPS5(
    const CAEStreamInfo& source)
{
  AudioCodec codec;
  uint32_t mode;
  switch (source.m_type)
  {
    case CAEStreamInfo::STREAM_TYPE_AC3: codec = AudioCodec::AC3; mode = 0; break;
    case CAEStreamInfo::STREAM_TYPE_EAC3: codec = AudioCodec::EAC3; mode = 3; break;
    case CAEStreamInfo::STREAM_TYPE_DTS_512:
    case CAEStreamInfo::STREAM_TYPE_DTS_1024:
    case CAEStreamInfo::STREAM_TYPE_DTS_2048:
    case CAEStreamInfo::STREAM_TYPE_DTSHD_CORE: codec = AudioCodec::DTS; mode = 2; break;
    case CAEStreamInfo::STREAM_TYPE_TRUEHD: codec = AudioCodec::TRUEHD; mode = 5; break;
    case CAEStreamInfo::STREAM_TYPE_DTSHD: codec = AudioCodec::DTSHD; mode = 6; break;
    case CAEStreamInfo::STREAM_TYPE_DTSHD_MA: codec = AudioCodec::DTSHD; mode = 7; break;
    default: return std::nullopt;
  }
  if (source.m_sampleRate != 48000 &&
      !(mode == 5 && (source.m_sampleRate == 96000 || source.m_sampleRate == 192000)))
    return std::nullopt;
  if ((mode == 6 || mode == 7) &&
      (source.m_dtsPeriod < 512 || source.m_dtsPeriod > 16384 ||
       (source.m_dtsPeriod & (source.m_dtsPeriod - 1)) != 0 ||
       source.m_frameSize > source.m_dtsPeriod * 4 - 20))
    return std::nullopt;
  const auto carrier = GetNativeAudioStreamFormatPS5(mode);
  if (!carrier || !carrier->qualified)
    return std::nullopt;
  return NativeAudioStreamSelection{codec, *carrier};
}

struct PcmAudioFormatPS5
{
  NativeAudioStreamFormat transport;
  AEDataFormat dataFormat;
  unsigned int audioBits;

  CAEChannelInfo Layout() const
  {
    return CAEChannelInfo(transport.outputChannels == 2 ? AE_CH_LAYOUT_2_0 :
                          transport.outputChannels == 6 ? AE_CH_LAYOUT_5_1 : AE_CH_LAYOUT_7_1);
  }
  unsigned int FrameBytes() const { return transport.outputChannels * transport.sampleBytes; }
};

inline std::vector<PcmAudioFormatPS5> GetPcmAudioFormatsPS5(
    const HdmiAudioCapabilities& capabilities)
{
  if (!capabilities.valid)
    return {{*GetNativeAudioStreamFormatPS5(19), AE_FMT_S16NE, 16}};

  constexpr std::array rates{44100u, 48000u, 88200u, 96000u, 176400u, 192000u};
  constexpr std::array masks{2u, 4u, 8u, 16u, 32u, 64u};
  std::vector<PcmAudioFormatPS5> formats;
  for (unsigned int rate = 0; rate < rates.size(); ++rate)
    for (unsigned int layout = 0; layout < 3; ++layout)
      for (unsigned int width = 0; width < 2; ++width)
      {
        const auto mode = GetNativeAudioStreamFormatPS5(11 + rate * 8 + layout * 2 + width);
        const unsigned int bits = width ? 24 : 16;
        const unsigned int depthMask = width ? 4 : 1;
        const bool supported = std::any_of(
            capabilities.descriptors.begin(), capabilities.descriptors.end(),
            [&](const AudioDescriptor& descriptor)
            {
              return descriptor.format == 1 && descriptor.channels >= mode->outputChannels &&
                     (descriptor.sampleRates & masks[rate]) && (descriptor.detail & depthMask);
            });
        if (supported)
          formats.push_back({*mode, width ? AE_FMT_S24NE4MSB : AE_FMT_S16NE, bits});
      }
  return formats;
}

inline std::optional<PcmAudioFormatPS5> SelectPcmAudioFormatPS5(
    const HdmiAudioCapabilities& capabilities, const AEAudioFormat& request)
{
  const auto formats = GetPcmAudioFormatsPS5(capabilities);
  std::optional<PcmAudioFormatPS5> best;
  const auto score = [&](const PcmAudioFormatPS5& format)
  {
    const auto channels = format.transport.outputChannels;
    const auto requested = request.m_channelLayout.Count();
    // Keep an available source rate; never turn a supported 48 kHz request into 96 kHz.
    const uint64_t rate = std::abs(static_cast<int64_t>(format.transport.sampleRate) -
                                   request.m_sampleRate);
    const uint64_t layout = channels > requested ? 100 + channels - requested : requested - channels;
    const bool prefer16 = request.m_dataFormat == AE_FMT_S16NE;
    return std::array<uint64_t, 3>{rate, layout, (format.audioBits == 16) != prefer16};
  };
  for (const auto& format : formats)
    if (!best || score(format) < score(*best))
      best = format;
  return best;
}
} // namespace KODI::PLATFORM::PS5
