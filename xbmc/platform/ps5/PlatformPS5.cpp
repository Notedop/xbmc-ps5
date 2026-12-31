/*
 *  Copyright (C) 2026 Team Kodi
 *  This file is part of Kodi - https://kodi.tv
 *
 *  SPDX-License-Identifier: GPL-2.0-or-later
 *  See LICENSES/README.md for more information.
 */

#include "PlatformPS5.h"
#include "ServiceBroker.h"

#include "cores/AudioEngine/Interfaces/AE.h"
#include "utils/log.h"

#include "filesystem/CurlFile.h"
#include "platform/ps5/input/PS5ImeDialog.h"
#include "platform/ps5/network/NetworkSelfTestPS5.h"
#include "platform/ps5/video/VideoDec2.h"

#include "platform/ps5/audio/AESinkPS5.h"
#include "platform/ps5/audio/AudioCapabilityServicePS5.h"
#include "platform/ps5/audio/AudioSettingsPS5.h"
#include "settings/SettingsComponent.h"
#include "windowing/ps5/WinSystemPS5GLContext.h"

#ifdef Log
#undef Log
#endif

CPlatformPS5::CPlatformPS5() = default;
CPlatformPS5::~CPlatformPS5() = default;

CPlatform* CPlatform::CreateInstance()
{
  return new CPlatformPS5();
}

bool CPlatformPS5::InitStageOne()
{
  if (!CPlatformPosix::InitStageOne())
    return false;

  // Exactly one window system and one audio sink exist on the console.
  KODI::WINDOWING::PS5::CWinSystemPS5GLContext::Register();
  CAESinkPS5::Register();

  // HTTPS: curl's compiled-in CA path is a path on the build machine, so the
  // bundled list goes to curl as a memory blob, as on Kodi's UWP platform
  XFILE::CCurlFile::PreloadCaCertsBlob();
  KODI::PLATFORM::PS5::StartNetworkSelfTest(); // debug.enabled only

  // main() preloads before sandbox escape; these calls return the cached result.
  const int32_t videodec = KODI::PLATFORM::PS5::CVideoDec2::LoadModule();
  if (videodec < 0)
    CLog::Log(LOGWARNING, "CPlatformPS5: video decoder module not loaded ({:#x})",
              static_cast<uint32_t>(videodec));
  if (!KODI::PLATFORM::PS5::CPS5ImeDialog::Preload())
    CLog::Log(LOGWARNING, "CPlatformPS5: native keyboard module not loaded");

  return true;
}

bool CPlatformPS5::InitStageThree()
{
  if (!CPlatformPosix::InitStageThree())
    return false;
  if (!m_audioSettings)
  {
    const auto settingsComponent = CServiceBroker::GetSettingsComponent();
    if (!settingsComponent)
    {
      CLog::Log(LOGERROR, "CPlatformPS5: audio settings component is unavailable");
      return false;
    }
    auto service = std::make_unique<KODI::PLATFORM::PS5::CAudioCapabilityServicePS5>(
        [] {
          if (auto* audioEngine = CServiceBroker::GetActiveAE())
          {
            CLog::Log(LOGDEBUG, "PS5 audio capabilities: queuing AudioEngine reconfiguration");
            audioEngine->DeviceChange();
          }
        },
        [this] { m_audioSettings->CheckStartupConfiguration(); });
    auto settings = std::make_unique<KODI::PLATFORM::PS5::CAudioSettingsPS5>(
        *service, settingsComponent->GetSettings());
    if (!settings->Initialize())
      return false;
    m_audioSettings = std::move(settings);
    {
      std::lock_guard lock(m_audioMutex);
      m_audioCapabilities = std::move(service);
      if (!m_audioCapabilities->Start())
      {
        m_audioSettings.reset();
        m_audioCapabilities.reset();
        return false;
      }
    }
  }
  return true;
}

void CPlatformPS5::DeinitStageThree()
{
  std::unique_ptr<KODI::PLATFORM::PS5::CAudioCapabilityServicePS5> service;
  {
    std::lock_guard lock(m_audioMutex);
    service = std::move(m_audioCapabilities);
  }
  if (service)
    service->Stop();
  m_audioSettings.reset();
  service.reset();
  CPlatformPosix::DeinitStageThree();
}

unsigned int CPlatformPS5::GetPcmChannelLimit() const
{
  std::lock_guard lock(m_audioMutex);
  if (!m_audioCapabilities)
    return 2;
  return KODI::PLATFORM::PS5::GetPcmChannelLimitPS5(
      m_audioCapabilities->Snapshot().capabilities.detected);
}

KODI::PLATFORM::PS5::HdmiAudioCapabilities CPlatformPS5::GetAudioCapabilities() const
{
  std::lock_guard lock(m_audioMutex);
  if (m_audioCapabilities)
    return m_audioCapabilities->Snapshot().capabilities.detected;
  return {};
}

KODI::PLATFORM::PS5::AudioPolicyDecision CPlatformPS5::GetAudioPolicyDecision(
    KODI::PLATFORM::PS5::AudioCodec codec, bool globalPassthrough, bool sourceEligible) const
{
  using namespace KODI::PLATFORM::PS5;
  std::lock_guard lock(m_audioMutex);
  if (m_audioCapabilities)
    return m_audioCapabilities->EvaluatePolicy(codec, globalPassthrough, sourceEligible);
  return EvaluateAudioPolicy(AudioCodecPolicy::AUTO, AudioCapability::UNKNOWN,
                             NativeAudioSupport::UNAVAILABLE, globalPassthrough, sourceEligible);
}
