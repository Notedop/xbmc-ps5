/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "AudioSettingsPS5.h"

#include "AudioCapabilityServicePS5.h"
#include "AudioFormatPS5.h"
#include "ServiceBroker.h"
#include "cores/AudioEngine/Interfaces/AE.h"
#include "cores/FFmpeg.h"
#include "dialogs/GUIDialogKaiToast.h"
#include "dialogs/GUIDialogYesNo.h"
#include "messaging/helpers/DialogOKHelper.h"
#include "resources/LocalizeStrings.h"
#include "resources/ResourcesComponent.h"
#include "settings/Settings.h"
#include "settings/lib/Setting.h"
#include "settings/lib/SettingsManager.h"
#include "utils/StringUtils.h"
#include "utils/log.h"

#include <array>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace KODI::PLATFORM::PS5
{
namespace
{
constexpr std::array<const char*, AUDIO_CODEC_COUNT> POLICY_SETTINGS{
    "audiooutput.ps5ac3policy", "audiooutput.ps5eac3policy", "audiooutput.ps5dtspolicy",
    "audiooutput.ps5truehdpolicy", "audiooutput.ps5dtshdpolicy"};
constexpr std::array<const char*, AUDIO_CODEC_COUNT> CODEC_NAMES{
    "AC3", "E-AC3", "DTS", "TrueHD", "DTS-HD"};
constexpr const char* REFRESH = "audiooutput.ps5refresh";
constexpr const char* STATUS = "audiooutput.ps5status";
constexpr const char* POLICY_VERSION = "audiooutput.ps5policyversion";
constexpr const char* MASTER = "audiooutput.passthrough";
constexpr const char* AUTO_CONFIGURE = "audiooutput.ps5autoconfigure";
constexpr const char* STARTUP_CHECK = "audiooutput.ps5checkstartup";
constexpr const char* TRANSCODE = "audiooutput.ps5transcode";
constexpr const char* CHANNELS = "audiooutput.channels";
constexpr const char* RATE = "audiooutput.samplerate";
constexpr const char* CONFIG = "audiooutput.config";

int PolicyLabel(AudioCodecPolicy policy)
{
  switch (policy)
  {
    case AudioCodecPolicy::AUTO:
      return 16316;
    case AudioCodecPolicy::FORCE_ON:
      return 41003;
    case AudioCodecPolicy::FORCE_OFF:
      return 41004;
  }

  CLog::Log(LOGERROR, "PS5 audio settings: invalid policy in status snapshot");
  return 41004;
}

int CapabilityLabel(AudioCapability capability)
{
  switch (capability)
  {
    case AudioCapability::SUPPORTED:
      return 41023;
    case AudioCapability::UNSUPPORTED:
      return 41024;
    case AudioCapability::UNKNOWN:
      return 41025;
  }
  CLog::Log(LOGERROR, "PS5 audio settings: invalid capability in status snapshot");
  return 41025;
}

struct AudioConfigurationProposal
{
  PcmAudioFormatPS5 pcm;
  bool passthrough;
  bool transcode;
  std::vector<std::pair<std::string, std::string>> settings;
};

std::optional<AudioConfigurationProposal> GetAutoConfiguration(
    const AudioCapabilitySnapshot& snapshot, int config)
{
  AEAudioFormat request;
  request.m_sampleRate = 48000;
  request.m_dataFormat = AE_FMT_FLOAT;
  request.m_channelLayout = AE_CH_LAYOUT_7_1;
  const auto pcm = SelectPcmAudioFormatPS5(snapshot.detected, request);
  if (!pcm)
  {
    CLog::Log(LOGERROR, "PS5 audio settings: capabilities have no executable PCM proposal");
    return std::nullopt;
  }
  bool passthrough = false;
  bool dolbyEncoder = false;
  for (std::size_t index = 0; index < AUDIO_CODEC_COUNT; ++index)
  {
    const bool allowed = EvaluateAudioPolicy(AudioCodecPolicy::AUTO,
        snapshot.detected.codecs[index], snapshot.native[index],
        config != AE_CONFIG_FIXED, true).enabled;
    passthrough |= allowed;
    if (allowed && (index == static_cast<std::size_t>(AudioCodec::AC3) ||
                    index == static_cast<std::size_t>(AudioCodec::EAC3)))
      dolbyEncoder |= avcodec_find_encoder(index == static_cast<std::size_t>(AudioCodec::AC3)
                                              ? AV_CODEC_ID_AC3 : AV_CODEC_ID_EAC3) != nullptr;
  }
  const int layout = pcm->transport.outputChannels == 8 ? AE_CH_LAYOUT_7_1 :
                     pcm->transport.outputChannels == 6 ? AE_CH_LAYOUT_5_1 : AE_CH_LAYOUT_2_0;
  std::vector<std::pair<std::string, std::string>> proposal{
      {"audiooutput.audiodevice", "PS5:main"}, {"audiooutput.passthroughdevice", "PS5:main"},
      {CHANNELS, std::to_string(layout)}, {RATE, std::to_string(pcm->transport.sampleRate)},
      {MASTER, passthrough ? "true" : "false"}, {TRANSCODE, dolbyEncoder ? "true" : "false"}};
  for (const char* id : POLICY_SETTINGS)
    proposal.emplace_back(id, "0");
  return AudioConfigurationProposal{*pcm, passthrough, dolbyEncoder, std::move(proposal)};
}
} // namespace

CAudioSettingsPS5::CAudioSettingsPS5(CAudioCapabilityServicePS5& service,
                                   std::shared_ptr<CSettings> settings)
  : m_service(service), m_settings(std::move(settings))
{
}

CAudioSettingsPS5::~CAudioSettingsPS5()
{
  if (m_registered)
  {
    m_settings->GetSettingsManager()->UnregisterCallback(this);
    m_settings->GetSettingsManager()->UnregisterSettingsHandler(this);
  }
}

bool CAudioSettingsPS5::Initialize()
{
  if (m_registered)
    return true;
  if (!m_settings || !m_settings->GetSettingsManager())
  {
    CLog::Log(LOGERROR, "PS5 audio settings: settings manager is unavailable");
    return false;
  }
  const auto master = m_settings->GetSetting(MASTER);
  if (!master || master->GetType() != SettingType::Boolean)
  {
    CLog::Log(LOGERROR, "PS5 audio settings: missing boolean passthrough master setting");
    return false;
  }
  const auto startupCheck = m_settings->GetSetting(STARTUP_CHECK);
  if (!startupCheck || startupCheck->GetType() != SettingType::Boolean)
  {
    CLog::Log(LOGERROR, "PS5 audio settings: missing boolean startup check setting");
    return false;
  }
  SettingsContainer callbacks{REFRESH, STATUS, MASTER, TRANSCODE, AUTO_CONFIGURE,
                               CHANNELS, RATE, CONFIG, STARTUP_CHECK};
  for (const char* id : POLICY_SETTINGS)
  {
    const auto setting = m_settings->GetSetting(id);
    if (!setting || setting->GetType() != SettingType::Integer)
    {
      CLog::Log(LOGERROR, "PS5 audio settings: missing integer policy {}", id);
      return false;
    }
    callbacks.insert(id);
  }
  for (const char* id : {REFRESH, STATUS, AUTO_CONFIGURE, POLICY_VERSION})
  {
    const auto setting = m_settings->GetSetting(id);
    const auto type = std::string{id} == POLICY_VERSION ? SettingType::Integer : SettingType::Action;
    if (!setting || setting->GetType() != type)
    {
      CLog::Log(LOGERROR, "PS5 audio settings: missing or invalid setting {}", id);
      return false;
    }
  }
  if (!MigrateSettings() || !LoadPolicies())
    return false;
  m_settings->GetSettingsManager()->RegisterCallback(this, callbacks);
  m_settings->GetSettingsManager()->RegisterSettingsHandler(this);
  m_registered = true;
  return true;
}

bool CAudioSettingsPS5::LoadPolicies()
{
  bool valid = true;
  std::array<AudioCodecPolicy, AUDIO_CODEC_COUNT> policies;
  for (std::size_t index = 0; index < POLICY_SETTINGS.size(); ++index)
  {
    const auto policy = static_cast<AudioCodecPolicy>(m_settings->GetInt(POLICY_SETTINGS[index]));
    if (policy != AudioCodecPolicy::AUTO && policy != AudioCodecPolicy::FORCE_ON &&
        policy != AudioCodecPolicy::FORCE_OFF)
    {
      CLog::Log(LOGERROR, "PS5 audio settings: invalid policy {}; blocking this codec",
                POLICY_SETTINGS[index]);
      policies[index] = AudioCodecPolicy::FORCE_OFF;
      valid = false;
    }
    else
      policies[index] = policy;
  }
  const int version = m_settings->GetInt(POLICY_VERSION);
  if (version > 2 || version < 0)
  {
    CLog::Log(LOGERROR, "PS5 audio settings: unsupported policy version {}", version);
    policies.fill(AudioCodecPolicy::FORCE_OFF);
    valid = false;
  }
  if (m_service.SetPolicies(policies) != AudioCapabilitySettingResult::APPLIED)
  {
    CLog::Log(LOGERROR, "PS5 audio settings: failed to load codec policies");
    return false;
  }
  return valid;
}

bool CAudioSettingsPS5::MigrateSettings()
{
  bool changed = false;
  for (const char* id : {"audiooutput.audiodevice", "audiooutput.passthroughdevice"})
  {
    const auto value = m_settings->GetString(id);
    const auto name = value.substr(0, value.find('|'));
    if (name == "PS5:native" || name == "PS5:legacy" || name == "PS5:main-no-flush" ||
        name == "PS5:main-legacy-advertisement")
    {
      if (!m_settings->SetString(id, "PS5:main"))
      {
        CLog::Log(LOGERROR, "PS5 audio settings: failed to migrate {}", id);
        KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41021});
        return false;
      }
      CLog::Log(LOGINFO, "PS5 audio settings: migrated {} from '{}' to PS5:main", id, value);
      changed = true;
    }
  }
  const int version = m_settings->GetInt(POLICY_VERSION);
  if (version < 0 || version > 2)
  {
    CLog::Log(LOGERROR, "PS5 audio settings: unsupported policy version {}", version);
    OnSettingsUnloaded();
    return false;
  }
  if (version < 2)
  {
    if (!m_settings->SetBool(TRANSCODE, m_settings->GetBool("audiooutput.ac3transcode")) ||
        !m_settings->SetInt(POLICY_VERSION, 2))
    {
      CLog::Log(LOGERROR, "PS5 audio settings: failed to migrate transcode preference");
      KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41021});
      return false;
    }
    changed = true;
  }
  if (changed && !m_settings->Save())
  {
    CLog::Log(LOGERROR, "PS5 audio settings: migrated settings could not be persisted");
    KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41021});
  }
  return true;
}

void CAudioSettingsPS5::OnSettingsLoaded()
{
  if (MigrateSettings())
  {
    if (LoadPolicies())
      if (auto* engine = CServiceBroker::GetActiveAE())
        engine->OnSettingsChange();
  }
}

void CAudioSettingsPS5::OnSettingsUnloaded()
{
  std::array<AudioCodecPolicy, AUDIO_CODEC_COUNT> policies;
  policies.fill(AudioCodecPolicy::FORCE_OFF);
  m_service.SetPolicies(policies);
}

void CAudioSettingsPS5::OnSettingChanged(const std::shared_ptr<const CSetting>& setting)
{
  if (!setting || m_applying)
    return;
  if (setting->GetId() == CHANNELS || setting->GetId() == RATE || setting->GetId() == CONFIG)
  {
    WarnPcmConfiguration();
    return;
  }
  if (setting->GetId() == MASTER || setting->GetId() == TRANSCODE ||
      setting->GetId() == STARTUP_CHECK)
  {
    if (setting->GetType() != SettingType::Boolean)
    {
      CLog::Log(LOGERROR, "PS5 audio settings: invalid boolean setting {}", setting->GetId());
      return;
    }
    const bool enabled = std::static_pointer_cast<const CSettingBool>(setting)->GetValue();
    SaveSetting(*setting, enabled);
    if (setting->GetId() == TRANSCODE)
      if (auto* engine = CServiceBroker::GetActiveAE())
        engine->OnSettingsChange();
    if (setting->GetId() == TRANSCODE && enabled)
      KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{13396}, CVariant{41038});
    return;
  }
  for (std::size_t index = 0; index < POLICY_SETTINGS.size(); ++index)
  {
    if (setting->GetId() != POLICY_SETTINGS[index])
      continue;
    if (setting->GetType() != SettingType::Integer)
    {
      m_service.SetPolicy(static_cast<AudioCodec>(index), AudioCodecPolicy::FORCE_OFF);
      CLog::Log(LOGERROR, "PS5 audio settings: invalid policy setting type {}", setting->GetId());
      return;
    }
    const auto policy = static_cast<AudioCodecPolicy>(
        std::static_pointer_cast<const CSettingInt>(setting)->GetValue());
    if (m_service.SetPolicy(static_cast<AudioCodec>(index), policy) !=
        AudioCapabilitySettingResult::APPLIED)
    {
      m_service.SetPolicy(static_cast<AudioCodec>(index), AudioCodecPolicy::FORCE_OFF);
      CLog::Log(LOGERROR, "PS5 audio settings: rejected policy {}; codec blocked", setting->GetId());
      return;
    }
    SaveSetting(*setting, static_cast<int>(policy));
    if (policy == AudioCodecPolicy::FORCE_ON)
      KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41018});
    return;
  }
}

void CAudioSettingsPS5::SaveSetting(const CSetting& setting, int value)
{
  if (!m_settings->Save())
  {
    CLog::Log(LOGERROR, "PS5 audio settings: setting {}={} could not be saved",
              setting.GetId(), value);
    KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41021});
  }
  else
    CLog::Log(LOGDEBUG, "PS5 audio settings: saved setting {}={}", setting.GetId(), value);
}

void CAudioSettingsPS5::OnSettingAction(const std::shared_ptr<const CSetting>& setting)
{
  if (!setting)
    return;
  if (setting->GetId() == REFRESH)
  {
    if (m_service.RequestRefresh())
      KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41019});
    else
      KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41016});
  }
  else if (setting->GetId() == STATUS)
    ShowStatus();
  else if (setting->GetId() == AUTO_CONFIGURE)
    AutoConfigure();
}

void CAudioSettingsPS5::WarnPcmConfiguration() const
{
  const auto snapshot = m_service.Snapshot().capabilities;
  const auto formats = GetPcmAudioFormatsPS5(snapshot.detected);
  const auto channels = CAEChannelInfo(static_cast<AEStdChLayout>(
      m_settings->GetInt(CHANNELS))).Count();
  const bool fixed = m_settings->GetInt(CONFIG) == AE_CONFIG_FIXED;
  const auto rate = static_cast<unsigned int>(m_settings->GetInt(RATE));
  if (std::none_of(formats.begin(), formats.end(), [&](const PcmAudioFormatPS5& format)
                   {
                     return format.transport.outputChannels >= channels &&
                            (!fixed || format.transport.sampleRate == rate);
                   }))
  {
    CLog::Log(LOGWARNING,
              "PS5 audio settings: configured PCM layout/rate exceeds current HDMI/Sys "
              "capabilities; settings retained, AE will negotiate a supported combination");
    KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{13396}, CVariant{41031});
  }
}

void CAudioSettingsPS5::AutoConfigure()
{
  const auto snapshot = m_service.Snapshot().capabilities;
  if (snapshot.refreshing)
  {
    KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41015});
    return;
  }
  const auto configuration = GetAutoConfiguration(snapshot, m_settings->GetInt(CONFIG));
  if (!configuration)
  {
    KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41032});
    return;
  }
  const auto& proposal = configuration->settings;
  for (const auto& [id, value] : proposal)
  {
    const auto setting = m_settings->GetSetting(id);
    if (!setting || !setting->CheckValidity(value))
    {
      CLog::Log(LOGERROR, "PS5 audio settings: invalid auto-configuration proposal {}={}", id, value);
      KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41032});
      return;
    }
  }
  const auto& strings = CServiceBroker::GetResourcesComponent().GetLocalizeStrings();
  const auto preview = StringUtils::Format(strings.Get(41033),
      snapshot.detected.valid ? strings.Get(41014) : strings.Get(41034),
      configuration->pcm.transport.outputChannels, configuration->pcm.transport.sampleRate,
      configuration->pcm.audioBits, strings.Get(configuration->passthrough ? 41023 : 41024),
      strings.Get(configuration->transcode ? 41023 : 41024),
      configuration->transcode && !m_settings->GetBool(TRANSCODE)
          ? "[CR][CR]" + strings.Get(41038) : "");
  if (!CGUIDialogYesNo::ShowAndGetInput(CVariant{41026}, CVariant{preview}))
    return;
  const auto current = m_service.Snapshot().capabilities;
  if (current.refreshing || current.generation != snapshot.generation ||
      current.request != snapshot.request || current.policies != snapshot.policies)
  {
    CLog::Log(LOGWARNING, "PS5 audio settings: snapshot changed during configuration preview");
    KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41035});
    return;
  }
  m_applying = true;
  bool applied = true;
  for (const auto& [id, value] : proposal)
  {
    if (!m_settings->GetSetting(id)->FromString(value))
    {
      CLog::Log(LOGERROR, "PS5 audio settings: partial auto-configuration; failed {}={}", id, value);
      applied = false;
      break;
    }
  }
  applied = LoadPolicies() && applied;
  m_applying = false;
  if (auto* engine = CServiceBroker::GetActiveAE())
    engine->OnSettingsChange();
  const auto after = m_service.Snapshot().capabilities;
  if (!applied || after.generation != snapshot.generation || after.request != snapshot.request ||
      !m_settings->Save())
  {
    CLog::Log(LOGERROR, "PS5 audio settings: auto-configuration partially applied or not saved");
    KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41036});
    return;
  }
  KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{41037});
}

void CAudioSettingsPS5::CheckStartupConfiguration()
{
  if (m_startupChecked)
    return;
  const auto snapshot = m_service.Snapshot().capabilities;
  if (snapshot.refreshing)
    return;
  m_startupChecked = true;
  if (!m_settings->GetBool(STARTUP_CHECK))
    return;

  int message = 41042;
  if (snapshot.detected.valid)
  {
    const auto configuration = GetAutoConfiguration(snapshot, m_settings->GetInt(CONFIG));
    if (configuration)
    {
      bool valid = true;
      bool mismatch = false;
      for (const auto& [id, value] : configuration->settings)
      {
        const auto setting = m_settings->GetSetting(id);
        if (!setting || !setting->CheckValidity(value))
        {
          CLog::Log(LOGERROR, "PS5 audio settings: invalid startup recommendation {}={}", id, value);
          valid = false;
          break;
        }
        auto configured = setting->ToString();
        if (id == "audiooutput.audiodevice" || id == "audiooutput.passthroughdevice")
          configured = configured.substr(0, configured.find('|'));
        mismatch |= configured != value;
      }
      if (valid && !mismatch)
      {
        CLog::Log(LOGDEBUG, "PS5 audio startup check: settings match Auto-configure");
        return;
      }
      if (valid)
        message = 41041;
    }
  }
  CLog::Log(LOGWARNING, "PS5 audio startup check: {}; settings unchanged",
            message == 41041 ? "settings differ from Auto-configure"
                             : "HDMI capabilities could not be validated");
  const auto& strings = CServiceBroker::GetResourcesComponent().GetLocalizeStrings();
  CGUIDialogKaiToast::QueueNotification(CGUIDialogKaiToast::Warning, strings.Get(41000),
                                       strings.Get(message), 8000);
}

void CAudioSettingsPS5::ShowStatus() const
{
  const auto& strings = CServiceBroker::GetResourcesComponent().GetLocalizeStrings();
  const AudioServiceSnapshot snapshot = m_service.Snapshot();
  int queryLabel = 41016;
  if (snapshot.capabilities.refreshing)
    queryLabel = 41015;
  else if (snapshot.monitor.status == AudioMonitorProbeResult::SUCCESS)
    queryLabel = 41014;
  else if (snapshot.monitor.status == AudioMonitorProbeResult::NOT_QUERIED)
    queryLabel = 41020;
  std::string text = StringUtils::Format(strings.Get(41012),
                                        strings.Get(queryLabel),
                                        snapshot.monitor.records.size());
  text += "[CR][CR]" + strings.Get(41013);
  for (std::size_t index = 0; index < POLICY_SETTINGS.size(); ++index)
    text += "[CR]" +
            StringUtils::Format(strings.Get(41017), CODEC_NAMES[index],
                                strings.Get(PolicyLabel(snapshot.capabilities.policies[index])),
                                strings.Get(CapabilityLabel(snapshot.capabilities.detected.codecs[index])));
  KODI::MESSAGING::HELPERS::ShowOKDialogText(CVariant{41000}, CVariant{std::move(text)});
}
} // namespace KODI::PLATFORM::PS5
