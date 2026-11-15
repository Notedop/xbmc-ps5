/*
 *  Copyright (C) 2026 Team Kodi
 *  This file is part of Kodi - https://kodi.tv
 *
 *  SPDX-License-Identifier: GPL-2.0-or-later
 *  See LICENSES/README.md for more information.
 */

#pragma once

#include "PcmChannelDiagnosticsPS5.h"
#include "AudioFormatPS5.h"
#include "cores/AudioEngine/Interfaces/AESink.h"
#include "cores/AudioEngine/Utils/AEDeviceInfo.h"

#include <cstdint>
#include <memory>
#include <string>
#include <optional>

/*!
 * \brief HDMI PCM and IEC sink using the shared native Sys transport.
 *
 * The hardware port consumes fixed blocks of `grain` frames; sceAudioOutOutput()
 * waits for queue capacity and paces the ActiveAE sink thread. AE owns sample
 * conversion, channel remapping, encoding and IEC packing.
 */
class CAESinkPS5 : public IAESink
{
public:
  const char* GetName() override { return "PS5"; }

  CAESinkPS5();
  ~CAESinkPS5() override;

  static void Register();
  static std::unique_ptr<IAESink> Create(std::string& device, AEAudioFormat& desiredFormat);
  static void EnumerateDevicesEx(AEDeviceInfoList& list, bool force);

  bool Initialize(AEAudioFormat& format, std::string& device) override;
  void Deinitialize() override;

  double GetCacheTotal() override;
  double GetLatency() override;
  unsigned int AddPackets(uint8_t** data, unsigned int frames, unsigned int offset) override;
  void GetDelay(AEDelayStatus& status) override;
  void Drain() override;
  void Flush() override;

private:
  enum class Transport { NONE, PCM, IEC };
  bool InitializePcm(AEAudioFormat& format);
  bool InitializeBitstream(AEAudioFormat& format);
  bool SendNullBursts(unsigned int milliseconds);

  KODI::PLATFORM::PS5::CNativeAudioStreamPS5 m_stream;
  Transport m_transport{Transport::NONE};
  std::optional<KODI::PLATFORM::PS5::NativeAudioStreamFormat> m_format;
  unsigned int m_frameBytes{0};
  bool m_pending{false};
  KODI::PLATFORM::PS5::CPcmChannelDiagnosticsPS5 m_pcmDiagnostics{"pcm-port"};
};
