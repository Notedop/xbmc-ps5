/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "AESinkPS5.h"

#include "ServiceBroker.h"
#include "cores/AudioEngine/AESinkFactory.h"
#include "cores/AudioEngine/Utils/AEBitstreamPacker.h"
#include "platform/ps5/PlatformPS5.h"
#include "settings/Settings.h"
#include "settings/SettingsComponent.h"
#include "utils/log.h"

#include <algorithm>
#include <array>
#include <climits>
#include <cstdlib>

using namespace KODI::PLATFORM::PS5;

CAESinkPS5::CAESinkPS5() : m_stream([] { std::_Exit(EXIT_FAILURE); })
{
}

CAESinkPS5::~CAESinkPS5()
{
  Deinitialize();
}

void CAESinkPS5::Register()
{
  AE::AESinkRegEntry entry;
  entry.sinkName = "PS5";
  entry.createFunc = CAESinkPS5::Create;
  entry.enumerateFunc = CAESinkPS5::EnumerateDevicesEx;
  AE::CAESinkFactory::RegisterSink(entry);
}

std::unique_ptr<IAESink> CAESinkPS5::Create(std::string& device, AEAudioFormat& format)
{
  auto sink = std::make_unique<CAESinkPS5>();
  if (sink->Initialize(format, device))
    return sink;
  return {};
}

void CAESinkPS5::EnumerateDevicesEx(AEDeviceInfoList& list, bool force)
{
  const auto& platform = static_cast<const CPlatformPS5&>(CServiceBroker::GetPlatform());
  const auto capabilities = platform.GetAudioCapabilities();
  const auto pcm = GetPcmAudioFormatsPS5(capabilities);
  if (!capabilities.valid)
    CLog::Log(LOGWARNING, "PS5 PCM: {}; advertising conservative stereo/48 kHz/16-bit Sys baseline",
              capabilities.reason);
  else if (pcm.empty())
    CLog::Log(LOGERROR, "PS5 PCM: valid HDMI capabilities have no supported Sys PCM combination");
  CAEDeviceInfo info;
  info.m_deviceName = "main";
  info.m_displayName = "PlayStation 5";
  info.m_displayNameExtra = "HDMI (native PCM / bitstream)";
  info.m_deviceType = AE_DEVTYPE_HDMI;
  info.m_wantsIECPassthrough = true;
  info.m_onlyPCM = false;
  info.m_transcodeFormats = {CAEStreamInfo::STREAM_TYPE_EAC3, CAEStreamInfo::STREAM_TYPE_AC3};
  info.m_transcodeSetting = "audiooutput.ps5transcode";
  info.m_supportsAudioConfigurationChanges = true;
  info.m_supportsRaw = [](const AEAudioFormat& format)
  {
    auto source = format.m_streamInfo;
    if (source.m_sampleRate == 0)
      source.m_sampleRate = 48000;
    // Player preflight knows the source rate before any DTS frame has been parsed.
    if (source.m_dtsPeriod == 0 && source.m_frameSize == 0 &&
        (source.m_type == CAEStreamInfo::STREAM_TYPE_DTSHD ||
         source.m_type == CAEStreamInfo::STREAM_TYPE_DTSHD_MA))
      source.m_dtsPeriod = source.m_type == CAEStreamInfo::STREAM_TYPE_DTSHD_MA ? 8192 : 2048;
    const auto selected = SelectNativeAudioStreamPS5(source);
    if (!selected)
      return false;
    const auto& platform = static_cast<const CPlatformPS5&>(CServiceBroker::GetPlatform());
    return platform.GetAudioPolicyDecision(selected->codec, true,
                                           format.m_dataFormat == AE_FMT_RAW).enabled;
  };
  for (const auto& format : pcm)
  {
    if (format.Layout().Count() > info.m_channels.Count())
      info.m_channels = format.Layout();
    if (std::find(info.m_sampleRates.begin(), info.m_sampleRates.end(),
                  format.transport.sampleRate) == info.m_sampleRates.end())
      info.m_sampleRates.push_back(format.transport.sampleRate);
    if (std::find(info.m_dataFormats.begin(), info.m_dataFormats.end(), format.dataFormat) ==
        info.m_dataFormats.end())
      info.m_dataFormats.push_back(format.dataFormat);
  }
  constexpr std::array types{
      CAEStreamInfo::STREAM_TYPE_AC3, CAEStreamInfo::STREAM_TYPE_EAC3,
      CAEStreamInfo::STREAM_TYPE_DTS_512, CAEStreamInfo::STREAM_TYPE_DTS_1024,
      CAEStreamInfo::STREAM_TYPE_DTS_2048, CAEStreamInfo::STREAM_TYPE_DTSHD_CORE,
      CAEStreamInfo::STREAM_TYPE_TRUEHD, CAEStreamInfo::STREAM_TYPE_DTSHD,
      CAEStreamInfo::STREAM_TYPE_DTSHD_MA};
  for (const auto type : types)
  {
    CAEStreamInfo source{};
    source.m_type = type;
    source.m_sampleRate = 48000;
    source.m_dtsPeriod = type == CAEStreamInfo::STREAM_TYPE_DTSHD_MA ? 8192 : 2048;
    if (SelectNativeAudioStreamPS5(source))
      info.m_streamTypes.push_back(type);
  }
  if (!info.m_streamTypes.empty())
    info.m_dataFormats.push_back(AE_FMT_RAW);
  info.m_onlyPassthrough = pcm.empty();
  // The PCM rate list is not the independent IEC carrier-rate contract.
  if (!info.m_dataFormats.empty())
    list.push_back(info);
}

bool CAESinkPS5::Initialize(AEAudioFormat& format, std::string& device)
{
  Deinitialize();
  if (device != "main")
  {
    CLog::Log(LOGERROR, "CAESinkPS5: unknown HDMI device '{}'", device);
    return false;
  }
  // Retain the route explicitly before RAW becomes an S16 IEC carrier.
  return format.m_dataFormat == AE_FMT_RAW ? InitializeBitstream(format) : InitializePcm(format);
}

bool CAESinkPS5::InitializePcm(AEAudioFormat& format)
{
  const auto& platform = static_cast<const CPlatformPS5&>(CServiceBroker::GetPlatform());
  const auto capabilities = platform.GetAudioCapabilities();
  const auto selected = SelectPcmAudioFormatPS5(capabilities, format);
  if (!selected)
  {
    CLog::Log(LOGERROR, "PS5 PCM: no executable HDMI/Sys format combination");
    return false;
  }
  if (!capabilities.valid)
    CLog::Log(LOGWARNING, "PS5 PCM: {}; using stereo/48 kHz/16-bit Sys baseline",
              capabilities.reason);
  const auto& transport = selected->transport;
  if (!m_stream.Open(transport.mode))
    return false;
  m_transport = Transport::PCM;
  m_format = transport;
  m_frameBytes = selected->FrameBytes();
  format.m_dataFormat = selected->dataFormat;
  format.m_sampleRate = transport.sampleRate;
  format.m_channelLayout = selected->Layout();
  format.m_frames = transport.grainFrames;
  format.m_frameSize = m_frameBytes;
  CLog::Log(LOGINFO,
            "PS5 PCM: Sys mode {}, {} Hz, {} output channels, {} input slots, "
            "{} audio bits in {}-byte slots, {} frames/grain; HDMI delivery requires qualification",
            transport.mode, transport.sampleRate, transport.outputChannels, transport.channels,
            selected->audioBits, transport.sampleBytes, transport.grainFrames);
  return true;
}

bool CAESinkPS5::InitializeBitstream(AEAudioFormat& format)
{
  const auto selected = SelectNativeAudioStreamPS5(format.m_streamInfo);
  if (!selected)
  {
    CLog::Log(LOGERROR, "PS5 bitstream: unsupported source/carrier request");
    return false;
  }
  const auto component = CServiceBroker::GetSettingsComponent();
  const auto settings = component ? component->GetSettings() : nullptr;
  if (!settings)
  {
    CLog::Log(LOGERROR, "PS5 bitstream: settings unavailable");
    return false;
  }
  const auto& platform = static_cast<const CPlatformPS5&>(CServiceBroker::GetPlatform());
  const bool enabled = settings->GetBool(CSettings::SETTING_AUDIOOUTPUT_PASSTHROUGH) &&
                       settings->GetInt(CSettings::SETTING_AUDIOOUTPUT_CONFIG) != AE_CONFIG_FIXED;
  if (!platform.GetAudioPolicyDecision(selected->codec, enabled, true).enabled)
  {
    CLog::Log(LOGERROR, "PS5 bitstream: current codec policy no longer permits this stream");
    return false;
  }
  const auto& carrier = selected->carrier;
  const CAEChannelInfo layout = CAEBitstreamPacker::GetOutputChannelMap(format.m_streamInfo);
  if (format.m_sampleRate != carrier.sampleRate || format.m_channelLayout != layout)
  {
    CLog::Log(LOGERROR, "PS5 bitstream: expected Kodi's exact IEC carrier rate and channel layout");
    return false;
  }
  if (!m_stream.Open(carrier.mode))
    return false;
  m_transport = Transport::IEC;
  m_format = carrier;
  m_frameBytes = carrier.FrameBytes();
  if (!SendNullBursts(400))
    return false;
  format.m_dataFormat = AE_FMT_S16NE;
  format.m_frames = carrier.grainFrames;
  format.m_frameSize = m_frameBytes;
  CLog::Log(LOGINFO, "PS5 bitstream: Sys mode {}, {} Hz IEC carrier, {} channels",
            carrier.mode, carrier.sampleRate, carrier.channels);
  return true;
}

bool CAESinkPS5::SendNullBursts(unsigned int milliseconds)
{
  if (m_transport != Transport::IEC || !m_format)
  {
    CLog::Log(LOGERROR, "PS5 bitstream: null burst without an active IEC carrier");
    return false;
  }
  std::array<uint8_t, 16384> silence{};
  silence[0] = 0x72;
  silence[1] = 0xf8;
  silence[2] = 0x1f;
  silence[3] = 0x4e;
  const auto& format = *m_format;
  const unsigned int grains = (milliseconds * format.sampleRate + 1000 * format.grainFrames - 1) /
                              (1000 * format.grainFrames);
  for (unsigned int index = 0; index < grains; ++index)
    if (!m_stream.Write(std::span(silence).first(format.GrainBytes())))
      return false;
  return true;
}

void CAESinkPS5::Deinitialize()
{
  Drain();
  m_pcmDiagnostics.Finish();
  m_stream.Close();
  m_transport = Transport::NONE;
  m_format.reset();
  m_frameBytes = 0;
  m_pending = false;
}

double CAESinkPS5::GetCacheTotal()
{
  return m_stream.GetCacheTotal();
}

double CAESinkPS5::GetLatency()
{
  return 0.0;
}

unsigned int CAESinkPS5::AddPackets(uint8_t** data, unsigned int frames, unsigned int offset)
{
  if (!frames)
    return 0;
  if (!m_frameBytes || !m_format || !data || !data[0])
  {
    CLog::Log(LOGERROR, "CAESinkPS5: packet without an active transport or data");
    return INT_MAX;
  }
  const uint8_t* start = data[0] + static_cast<std::size_t>(offset) * m_frameBytes;
  const std::span<const uint8_t> bytes(start, static_cast<std::size_t>(frames) * m_frameBytes);
  bool success;
  if (m_transport == Transport::PCM)
  {
    if (CServiceBroker::GetLogging().IsLogLevelLogged(LOGDEBUG))
    {
      m_pcmDiagnostics.Configure(m_format->sampleRate, m_format->outputChannels,
                                  m_format->outputChannels == 2 ? "FL,FR" :
                                  m_format->outputChannels == 6 ? "FL,FR,FC,LFE,BL,BR" :
                                                                  "FL,FR,FC,LFE,BL,BR,SL,SR",
                                  "Sys/" + std::to_string(m_format->mode));
      if (m_format->sampleBytes == 2)
        m_pcmDiagnostics.Add<int16_t>(&start, frames, false);
      else
        m_pcmDiagnostics.Add<int32_t>(&start, frames, false);
    }
    else
      m_pcmDiagnostics.Finish();
    success = m_stream.WritePcm(bytes);
  }
  else
  {
    if (!m_pending && bytes.size() >= 8)
      CLog::Log(LOGINFO,
                "PS5 bitstream: first carrier mode={} preamble={:02x}{:02x}{:02x}{:02x} "
                "pc={:#x} pd={} bytes={}; framing only, not receiver acceptance",
                m_format->mode, start[0], start[1], start[2], start[3],
                start[4] | (static_cast<unsigned int>(start[5]) << 8),
                start[6] | (static_cast<unsigned int>(start[7]) << 8), bytes.size());
    success = m_stream.Write(bytes);
  }
  if (!success)
  {
    m_frameBytes = 0;
    m_pending = false;
    return INT_MAX;
  }
  m_pending = true;
  return frames;
}

void CAESinkPS5::GetDelay(AEDelayStatus& status)
{
  status.SetDelay(m_stream.GetDelay());
}

void CAESinkPS5::Drain()
{
  if (!m_frameBytes || !m_pending || !m_stream.Drain())
    return;
  if (m_transport == Transport::IEC && (!SendNullBursts(500) || !m_stream.Drain()))
    return;
  m_pending = false;
}

void CAESinkPS5::Flush()
{
  m_pcmDiagnostics.Finish();
  if (!m_frameBytes)
    return;
  m_pending = false;
  if (m_stream.Flush() && m_transport == Transport::IEC)
    SendNullBursts(400);
}
