#!/usr/bin/env python3
"""Exercise the actual PS5 policy bridge and validate its settings resources."""
# SPDX-License-Identifier: GPL-2.0-or-later

import json
import importlib
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import ps5_test_paths

ROOT = ps5_test_paths.ROOT

SETTINGS = r"""
#pragma once
#include "settings/lib/ISettingCallback.h"
#include "settings/lib/ISettingsHandler.h"
#include <map>
#include <functional>
#include <set>
#include <string>
#include <vector>
enum class SettingType { Integer, Action, Boolean, String };
inline std::string rejectSetting, failApply;
class CSetting
{
public:
  CSetting(std::string id, SettingType type) : id(std::move(id)), type(type) {}
  virtual ~CSetting() = default;
  const std::string& GetId() const { return id; }
  SettingType GetType() const { return type; }
  virtual bool CheckValidity(const std::string&) const { return id != rejectSetting; }
  virtual bool FromString(const std::string&) { return id != failApply; }
  virtual std::string ToString() const { return {}; }
  std::function<void()> onChanged;
private:
  std::string id;
  SettingType type;
};
class CSettingInt : public CSetting
{
public:
  CSettingInt(std::string id, int value) : CSetting(std::move(id), SettingType::Integer), value(value) {}
  int GetValue() const { return value; }
  std::string ToString() const override { return std::to_string(value); }
  bool FromString(const std::string& text) override {
    if (GetId() == failApply) return false;
    value = std::stoi(text); if(onChanged) onChanged(); return true;
  }
  int value;
};
class CSettingBool : public CSetting
{
public:
  CSettingBool(std::string id, bool value) : CSetting(std::move(id), SettingType::Boolean), value(value) {}
  bool GetValue() const { return value; }
  std::string ToString() const override { return value ? "true" : "false"; }
  bool FromString(const std::string& text) override {
    if (GetId() == failApply) return false;
    value = text == "true"; if(onChanged) onChanged(); return true;
  }
  bool value;
};
class CSettingString : public CSetting {
public:
 CSettingString(std::string id, std::string value) :
   CSetting(std::move(id), SettingType::String), value(std::move(value)) {}
 bool FromString(const std::string& text) override {
   if(GetId()==failApply) return false;
   value=text; if(onChanged) onChanged(); return true;
 }
 std::string value;
 std::string ToString() const override { return value; }
};
using SettingsContainer = std::set<std::string, std::less<>>;
class CSettingsManager
{
public:
  void RegisterCallback(ISettingCallback* value, const SettingsContainer& ids)
  {
    callback = value;
    callbacks = ids;
    ++registrations;
  }
  void RegisterSettingsHandler(ISettingsHandler* value) { handler = value; }
  void UnregisterCallback(ISettingCallback*) { callback = nullptr; ++unregistrations; }
  void UnregisterSettingsHandler(ISettingsHandler*) { handler = nullptr; }
  ISettingCallback* callback{nullptr};
  ISettingsHandler* handler{nullptr};
  SettingsContainer callbacks;
  int registrations{0}, unregistrations{0};
};
class CSettings
{
public:
  CSettingsManager* GetSettingsManager() { return &manager; }
  std::shared_ptr<CSetting> GetSetting(const std::string& id) const
  {
    const auto found = values.find(id);
    if(found == values.end()) return nullptr;
    found->second->onChanged = [this,id] {
      if(manager.callback && manager.callbacks.contains(id))
        manager.callback->OnSettingChanged(values.at(id));
    };
    return found->second;
  }
  int GetInt(const std::string& id) const
  {
    return std::static_pointer_cast<CSettingInt>(values.at(id))->value;
  }
  bool GetBool(const std::string& id) const
  {
    return std::static_pointer_cast<CSettingBool>(values.at(id))->value;
  }
  std::string GetString(const std::string& id) const
  { return std::static_pointer_cast<CSettingString>(values.at(id))->value; }
  bool SetString(const std::string& id, const std::string& value)
  { writes.push_back(id); return GetSetting(id)->FromString(value); }
  bool SetBool(const std::string& id, bool value)
  {
    std::static_pointer_cast<CSettingBool>(values.at(id))->value = value;
    writes.push_back(id);
    if (manager.callback && manager.callbacks.contains(id))
      manager.callback->OnSettingChanged(values.at(id));
    return true;
  }
  bool SetInt(const std::string& id, int value)
  {
    std::static_pointer_cast<CSettingInt>(values.at(id))->value = value;
    writes.push_back(id);
    if (manager.callback && manager.callbacks.contains(id))
      manager.callback->OnSettingChanged(values.at(id));
    return true;
  }
  bool Save()
  {
    ++saves;
    if (!saveOK) return false;
    for (const auto& [id, setting] : values)
      if (setting->GetType() == SettingType::Integer)
        stored[id] = std::static_pointer_cast<CSettingInt>(setting)->value;
      else if (setting->GetType() == SettingType::Boolean)
        stored[id] = std::static_pointer_cast<CSettingBool>(setting)->value;
    return true;
  }
  CSettingsManager manager;
  std::map<std::string, std::shared_ptr<CSetting>> values;
  std::map<std::string, int> stored;
  std::vector<std::string> writes;
  int saves{0};
  bool saveOK{true};
};
"""

RESOURCES = r"""
#pragma once
#include <string>
class CLocalizeStrings
{
public:
  std::string Get(int id) const
  {
    if (id == 16316) return "Auto";
    if (id == 41003) return "Force on";
    if (id == 41004) return "Force off";
    if (id == 41012) return "{0}: {1}";
    if (id == 41017) return "{0}: {1}; {2}";
    if (id == 41023) return "Supported";
    if (id == 41024) return "Not supported";
    if (id == 41033) return "PCM: {1} channels; Passthrough: {4}; Transcoding: {5}{6}";
    if (id == 41038) return "Enabling transcoding may result in audible audio delays. This can be managed by defining audio offsets.";
    return std::to_string(id);
  }
};
class CResourcesComponent
{
public:
  const CLocalizeStrings& GetLocalizeStrings() const { return strings; }
private:
  CLocalizeStrings strings;
};
class CServiceBroker
{
public:
  struct AudioEngine
  {
    int changes{0};
    void OnSettingsChange() { ++changes; }
  };
  static AudioEngine* GetActiveAE() { static AudioEngine engine; return &engine; }
  static CResourcesComponent& GetResourcesComponent()
  {
    static CResourcesComponent resources;
    return resources;
  }
};
"""

DIALOG = r"""
#pragma once
#include <string>
#include <vector>
class CVariant
{
public:
  CVariant(int id) : id(id) {}
  CVariant(std::string text) : text(std::move(text)) {}
  int id{0};
  std::string text;
};
inline std::vector<CVariant> dialogs;
inline std::vector<CVariant> dialogHeadings;
namespace KODI::MESSAGING::HELPERS
{
  inline bool ShowOKDialogText(const CVariant& heading, const CVariant& text)
  {
    dialogHeadings.push_back(heading);
    dialogs.push_back(text);
    return true;
  }
}
"""

FORMAT = r"""
#pragma once
#include <array>
#include <sstream>
#include <string>
struct StringUtils
{
  template<class T> static std::string Text(const T& value)
  {
    std::ostringstream stream;
    stream << value;
    return stream.str();
  }
  template<class... Args> static std::string Format(std::string format, const Args&... args)
  {
    const std::array values{Text(args)...};
    for (std::size_t i = 0; i < values.size(); ++i)
    {
      const auto token = "{" + std::to_string(i) + "}";
      const auto position = format.find(token);
      if (position != std::string::npos) format.replace(position, token.size(), values[i]);
    }
    return format;
  }
};
"""

LOG = r"""
#pragma once
#include <atomic>
enum { LOGDEBUG, LOGINFO, LOGWARNING, LOGERROR };
inline std::atomic<int> errors{0};
struct CLog
{
  template<class... Args> static void Log(int level, const char*, Args&&...)
  {
    if (level == LOGERROR) ++errors;
  }
};
"""

HARNESS = r"""
#include "ServiceBroker.h"
#include "platform/ps5/audio/AudioSettingsPS5.h"
#include "platform/ps5/audio/AudioCapabilityServicePS5.h"
#include "platform/ps5/audio/AudioEdidPS5.h"
#include "cores/FFmpeg.h"
#include "cores/AudioEngine/Utils/AEChannelData.h"
#include "settings/Settings.h"
#include "messaging/helpers/DialogOKHelper.h"
#include "dialogs/GUIDialogYesNo.h"
#include "dialogs/GUIDialogKaiToast.h"
#include "utils/log.h"
#include <cassert>
#include <chrono>
#include <thread>
using namespace KODI::PLATFORM::PS5;
const std::array<const char*, 5> ids{
  "audiooutput.ps5ac3policy", "audiooutput.ps5eac3policy", "audiooutput.ps5dtspolicy",
  "audiooutput.ps5truehdpolicy", "audiooutput.ps5dtshdpolicy"};
std::atomic<unsigned int> queries{0};
std::atomic<unsigned int> advertisedChannels{0};
std::atomic<unsigned int> dolbyMask{0};
namespace KODI::PLATFORM::PS5
{

std::optional<HdmiConnectionCounters> QueryHdmiConnectionCountersPS5()
{
  return HdmiConnectionCounters{0, 0};
}

HdmiAudioCapabilities QueryAudioEdidPS5()
{
  return {};
}

AudioMonitorQueryResult QueryAudioMonitorPS5()
{
  ++queries;
  const auto channels = advertisedChannels.load();
  if (channels != 0)
  {
    std::vector<std::array<uint8_t, 8>> records{
        {1, static_cast<uint8_t>(channels), 7, 0, 7, 0, 0, 0}};
    if (dolbyMask & 1)
      records.push_back({2, 6, 0x50, 0, 7, 0, 0, 0});
    if (dolbyMask & 2)
      records.push_back({10, 8, 1, 0, 4, 0, 0, 0});
    return {AudioMonitorProbeResult::SUCCESS, records, "Native HDMI records"};
  }
  return {AudioMonitorProbeResult::SUCCESS, {{1,2,3,4,5,6,7,8}}, "Opaque native records"};
}
}
std::shared_ptr<CSettings> Settings()
{
  auto settings = std::make_shared<CSettings>();
  for (const char* id : ids)
    settings->values[id] = std::make_shared<CSettingInt>(id, 0);
  for (const char* id : {"audiooutput.ps5refresh", "audiooutput.ps5status", "audiooutput.ps5autoconfigure"})
    settings->values[id] = std::make_shared<CSetting>(id, SettingType::Action);
  for (const char* id : {"audiooutput.ps5policyversion", "audiooutput.ac3passthrough"})
    settings->values[id] = std::make_shared<CSettingInt>(id, id == std::string{"audiooutput.ps5policyversion"} ? 0 : 1);
  settings->values["audiooutput.passthrough"] = std::make_shared<CSettingBool>("audiooutput.passthrough", true);
  settings->values["audiooutput.ps5checkstartup"] =
      std::make_shared<CSettingBool>("audiooutput.ps5checkstartup", true);
  for(const char* id:{"audiooutput.ac3transcode","audiooutput.ps5transcode"})
    settings->values[id]=std::make_shared<CSettingBool>(id,false);
  for(const char* id:{"audiooutput.channels","audiooutput.samplerate","audiooutput.config"})
    settings->values[id]=std::make_shared<CSettingInt>(id,
      std::string(id)=="audiooutput.samplerate"?48000:std::string(id)=="audiooutput.channels"?1:2);
  for(const char* id:{"audiooutput.audiodevice","audiooutput.passthroughdevice"})
    settings->values[id]=std::make_shared<CSettingString>(id,"PS5:main");
  return settings;
}
void Ready(CAudioCapabilityServicePS5& service)
{
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(3);
  while (service.Snapshot().capabilities.refreshing)
  {
    assert(std::chrono::steady_clock::now() < deadline);
    std::this_thread::yield();
  }
}
void AllPolicies(CAudioCapabilityServicePS5& service, AudioCodecPolicy expected)
{
  for (const auto policy : service.Snapshot().capabilities.policies) assert(policy == expected);
}
int main()
{
  CAudioCapabilityServicePS5 service;
  assert(service.EvaluatePolicy(AudioCodec::AC3, true, true).reason ==
         AudioPolicyReason::NATIVE_UNAVAILABLE);
  assert(service.EvaluatePolicy(AudioCodec::AC3, false, true).reason ==
         AudioPolicyReason::GLOBAL_DISABLED);
  assert(service.EvaluatePolicy(AudioCodec::AC3, true, false).reason ==
         AudioPolicyReason::SOURCE_INELIGIBLE);
  const int previousErrors = errors;
  assert(service.EvaluatePolicy(AudioCodec::COUNT, true, true).reason ==
         AudioPolicyReason::INVALID_POLICY);
  assert(service.EvaluatePolicy(static_cast<AudioCodec>(-1), true, true).reason ==
         AudioPolicyReason::INVALID_POLICY);
  assert(errors == previousErrors + 2);
  auto settings = Settings();
  {
    CAudioSettingsPS5 bridge(service, settings);
    assert(bridge.Initialize() && bridge.Initialize());
    assert(settings->manager.registrations == 1 && settings->manager.callbacks.size() == 14);
    assert(settings->GetInt("audiooutput.ps5policyversion") == 2 && settings->saves == 1);
    assert((settings->writes == std::vector<std::string>{
      "audiooutput.ps5transcode","audiooutput.ps5policyversion"}));
    AllPolicies(service, AudioCodecPolicy::AUTO);
    assert(queries == 0);
    settings->SetInt(ids[0], 1);
    assert(settings->stored.at(ids[0]) == 1 && settings->saves == 2);
    assert(dialogs.back().id == 41018);
    auto snapshot = service.Snapshot().capabilities;
    assert(snapshot.policies[0] == AudioCodecPolicy::FORCE_ON);
    assert(EvaluateAudioPolicy(snapshot.policies[0], AudioCapability::SUPPORTED,
                               snapshot.native[0], true, true).enabled);
    settings->SetInt(ids[1], 2);
    assert(service.Snapshot().capabilities.policies[1] == AudioCodecPolicy::FORCE_OFF);
    assert(settings->stored.at(ids[1]) == 2 && settings->saves == 3);
    bridge.OnSettingAction(settings->GetSetting("audiooutput.ps5refresh"));
    assert(dialogs.back().id == 41016 && queries == 0);
    assert(service.Start());
    Ready(service);
    for (std::size_t index = 0; index < AUDIO_CODEC_COUNT; ++index)
      assert(service.EvaluatePolicy(static_cast<AudioCodec>(index), true, true).enabled ==
             (index == 0));
    bridge.OnSettingAction(settings->GetSetting("audiooutput.ps5refresh"));
    assert(dialogs.back().id == 41019);
    Ready(service);
    assert(queries == 2);
    bridge.OnSettingAction(settings->GetSetting("audiooutput.ps5status"));
    assert(dialogs.back().text.find("41013") != std::string::npos);
    assert(dialogs.back().text.find("AC3: Force on") != std::string::npos);
    assert(dialogs.back().text.find("E-AC3: Force off") != std::string::npos);
    assert(settings->GetBool("audiooutput.passthrough"));
    assert(settings->GetInt("audiooutput.ac3passthrough") == 1);
  }
  assert(!settings->manager.callback && !settings->manager.handler);
  assert(settings->manager.unregistrations == 1);
  {
    auto restarted = Settings();
    for (const auto& [id, value] : settings->stored)
      if (restarted->values.at(id)->GetType() == SettingType::Boolean)
        std::static_pointer_cast<CSettingBool>(restarted->values.at(id))->value = value;
      else
        std::static_pointer_cast<CSettingInt>(restarted->values.at(id))->value = value;
    CAudioSettingsPS5 bridge(service, restarted);
    assert(bridge.Initialize() && restarted->saves == 0);
    assert(service.Snapshot().capabilities.policies[0] == AudioCodecPolicy::FORCE_ON);
    bridge.OnSettingsUnloaded();
    AllPolicies(service, AudioCodecPolicy::FORCE_OFF);
    for (const char* id : ids)
      std::static_pointer_cast<CSettingInt>(restarted->values.at(id))->value = 0;
    const auto changes = CServiceBroker::GetActiveAE()->changes;
    bridge.OnSettingsLoaded();
    assert(CServiceBroker::GetActiveAE()->changes == changes + 1);
    AllPolicies(service, AudioCodecPolicy::AUTO);
    restarted->SetInt(ids[0], 99);
    assert(service.Snapshot().capabilities.policies[0] == AudioCodecPolicy::FORCE_OFF);
  }
  {
    auto storedOverride = Settings();
    std::static_pointer_cast<CSettingInt>(storedOverride->values.at(ids[0]))->value = 1;
    CAudioSettingsPS5 bridge(service, storedOverride);
    assert(bridge.Initialize());
    assert(service.Snapshot().capabilities.policies[0] == AudioCodecPolicy::FORCE_ON);
    assert(storedOverride->stored.at(ids[0]) == 1);
  }
  {
    auto automaticSave = Settings();
    CAudioSettingsPS5 bridge(service, automaticSave);
    assert(bridge.Initialize());
    for (std::size_t index = 0; index < ids.size(); ++index)
    {
      for (int policy : {2, 1, 0})
      {
        automaticSave->SetInt(ids[index], policy);
        assert(automaticSave->stored.at(ids[index]) == policy);
        assert(service.Snapshot().capabilities.policies[index] ==
               static_cast<AudioCodecPolicy>(policy));
      }
    }
    assert(automaticSave->GetBool("audiooutput.passthrough"));
    assert(automaticSave->GetInt("audiooutput.ac3passthrough") == 1);
    for (bool enabled : {false, true})
    {
      const int saves = automaticSave->saves;
      automaticSave->SetBool("audiooutput.passthrough", enabled);
      assert(automaticSave->stored.at("audiooutput.passthrough") == enabled);
      assert(automaticSave->saves == saves + 1);
      AllPolicies(service, AudioCodecPolicy::AUTO);
    }
    for (bool enabled : {true, false})
    {
      const auto count = dialogs.size();
      const int saves = automaticSave->saves;
      const auto changes = CServiceBroker::GetActiveAE()->changes;
      automaticSave->SetBool("audiooutput.ps5transcode", enabled);
      assert(CServiceBroker::GetActiveAE()->changes == changes + 1);
      assert(automaticSave->stored.at("audiooutput.ps5transcode") == enabled);
      assert(automaticSave->saves == saves + 1);
      assert(dialogs.size() == count + (enabled ? 1 : 0));
      if (enabled)
      {
        assert(dialogs.back().id == 41038);
        assert(dialogHeadings.back().id == 13396);
      }
    }
  }
  {
    auto failedSave = Settings();
    failedSave->saveOK = false;
    const int before = errors;
    CAudioSettingsPS5 bridge(service, failedSave);
    assert(bridge.Initialize());
    assert(errors == before + 1 && failedSave->saves == 1);
    AllPolicies(service, AudioCodecPolicy::AUTO);
    failedSave->saveOK = true;
    failedSave->SetInt(ids[0], 2);
    assert(failedSave->stored.at(ids[0]) == 2);
    failedSave->saveOK = false;
    const int errorsBeforeChange = errors;
    const auto dialogsBeforeChange = dialogs.size();
    failedSave->SetInt(ids[0], 0);
    assert(errors == errorsBeforeChange + 1);
    assert(dialogs.size() == dialogsBeforeChange + 1 && dialogs.back().id == 41021);
    assert(failedSave->stored.at(ids[0]) == 2);
    assert(service.Snapshot().capabilities.policies[0] == AudioCodecPolicy::AUTO);
    const int beforeMaster = errors;
    failedSave->SetBool("audiooutput.passthrough", false);
    assert(errors == beforeMaster + 1 && dialogs.back().id == 41021);
    assert(!failedSave->GetBool("audiooutput.passthrough"));
    assert(failedSave->stored.at("audiooutput.passthrough") == 1);
  }
  {
    auto invalid = Settings();
    invalid->values.erase(ids[0]);
    CAudioSettingsPS5 missing(service, invalid);
    assert(!missing.Initialize() && invalid->manager.registrations == 0);
    invalid = Settings();
    std::static_pointer_cast<CSettingInt>(invalid->values.at(ids[0]))->value = 99;
    CAudioSettingsPS5 badValue(service, invalid);
    assert(!badValue.Initialize());
    assert(service.Snapshot().capabilities.policies[0] == AudioCodecPolicy::FORCE_OFF);
    invalid = Settings();
    std::static_pointer_cast<CSettingInt>(invalid->values.at("audiooutput.ps5policyversion"))->value = 3;
    CAudioSettingsPS5 badVersion(service, invalid);
    assert(!badVersion.Initialize());
    AllPolicies(service, AudioCodecPolicy::FORCE_OFF);
    CAudioSettingsPS5 unavailable(service, nullptr);
    assert(!unavailable.Initialize());
    invalid = Settings();
    invalid->values.erase("audiooutput.passthrough");
    CAudioSettingsPS5 missingMaster(service, invalid);
    assert(!missingMaster.Initialize());
    invalid = Settings();
    invalid->values["audiooutput.passthrough"] = std::make_shared<CSettingInt>("audiooutput.passthrough", 1);
    CAudioSettingsPS5 badMaster(service, invalid);
    assert(!badMaster.Initialize());
  }
  {
    auto migrated = Settings();
    migrated->SetString("audiooutput.audiodevice", "PS5:main-no-flush|Old PCM");
    migrated->SetString("audiooutput.passthroughdevice", "PS5:native|Old bitstream");
    migrated->SetBool("audiooutput.ac3transcode", true);
    CAudioSettingsPS5 bridge(service,migrated);
    assert(bridge.Initialize());
    assert(migrated->GetString("audiooutput.audiodevice")=="PS5:main");
    assert(migrated->GetString("audiooutput.passthroughdevice")=="PS5:main");
    assert(migrated->GetBool("audiooutput.ps5transcode"));
    const auto saves=migrated->saves;
    confirm=false;
    bridge.OnSettingAction(migrated->GetSetting("audiooutput.ps5autoconfigure"));
    assert(migrated->saves==saves && migrated->GetBool("audiooutput.ps5transcode"));
    confirm=true;
    rejectSetting="audiooutput.samplerate";
    bridge.OnSettingAction(migrated->GetSetting("audiooutput.ps5autoconfigure"));
    assert(dialogs.back().id==41032 && migrated->saves==saves);
    rejectSetting.clear();
    duringDialog=[&] { assert(service.RequestRefresh()); };
    bridge.OnSettingAction(migrated->GetSetting("audiooutput.ps5autoconfigure"));
    assert(dialogs.back().id==41035 && migrated->saves==saves);
    duringDialog={};
    Ready(service);
    bridge.OnSettingAction(migrated->GetSetting("audiooutput.ps5autoconfigure"));
    assert(dialogs.back().id==41037 && migrated->saves==saves+1);
    assert(migrated->GetInt("audiooutput.channels")==1);
    assert(!migrated->GetBool("audiooutput.ps5transcode"));
    AllPolicies(service,AudioCodecPolicy::AUTO);
    migrated->saveOK=false;
    bridge.OnSettingAction(migrated->GetSetting("audiooutput.ps5autoconfigure"));
    assert(dialogs.back().id==41036);
    migrated->saveOK=true;
    failApply="audiooutput.samplerate";
    bridge.OnSettingAction(migrated->GetSetting("audiooutput.ps5autoconfigure"));
    assert(dialogs.back().id==41036);
    failApply.clear();
    migrated->SetInt("audiooutput.channels",10);
    assert(dialogs.back().id==41031 && migrated->GetInt("audiooutput.channels")==10);
    assert(dialogHeadings.back().id==13396);
  }
  {
    auto automatic = Settings();
    CAudioSettingsPS5 bridge(service, automatic);
    assert(bridge.Initialize());
    for (unsigned int channels : {2, 8})
      for (unsigned int detected = 0; detected < 4; ++detected)
      {
        advertisedChannels = channels;
        dolbyMask = detected;
        assert(service.RequestRefresh());
        Ready(service);
        for (unsigned int encoders = 0; encoders < 4; ++encoders)
          for (int config : {1, 2})
          {
            ac3EncoderAvailable = (encoders & 1) != 0;
            eac3EncoderAvailable = (encoders & 2) != 0;
            automatic->SetInt("audiooutput.config", config);
            automatic->SetBool("audiooutput.passthrough", false);
            automatic->SetBool("audiooutput.ps5transcode", false);
            std::array<AudioCodecPolicy, AUDIO_CODEC_COUNT> off;
            off.fill(AudioCodecPolicy::FORCE_OFF);
            assert(service.SetPolicies(off) == AudioCapabilitySettingResult::APPLIED);
            const auto dialogsBeforeApply = dialogs.size();
            const auto changesBeforeApply = CServiceBroker::GetActiveAE()->changes;
            bridge.OnSettingAction(automatic->GetSetting("audiooutput.ps5autoconfigure"));
            assert(CServiceBroker::GetActiveAE()->changes == changesBeforeApply + 1);
            const bool passthrough = detected != 0 && config != 1;
            const bool transcode = (detected & encoders) != 0 && config != 1;
            assert(dialogs.back().id == 41037);
            assert(dialogs.size() == dialogsBeforeApply + 1);
            assert((lastPreview.find("Enabling transcoding may result in audible audio delays.") !=
                    std::string::npos) == transcode);
            assert(automatic->GetBool("audiooutput.passthrough") == passthrough);
            assert(automatic->GetBool("audiooutput.ps5transcode") == transcode);
            assert(automatic->GetInt("audiooutput.channels") ==
                   (channels == 8 ? AE_CH_LAYOUT_7_1 : AE_CH_LAYOUT_2_0));
            assert(lastPreview.find(std::string{"Passthrough: "} +
                   (passthrough ? "Supported" : "Not supported")) != std::string::npos);
            assert(lastPreview.find(std::string{"Transcoding: "} +
                   (transcode ? "Supported" : "Not supported")) != std::string::npos);
            assert(automatic->stored.at("audiooutput.ps5transcode") == transcode);
            AllPolicies(service, AudioCodecPolicy::AUTO);
            if (transcode)
            {
              bridge.OnSettingAction(automatic->GetSetting("audiooutput.ps5autoconfigure"));
              assert(lastPreview.find("Enabling transcoding may result in audible audio delays.") ==
                     std::string::npos);
            }
          }
      }
    ac3EncoderAvailable = eac3EncoderAvailable = true;
  }
  advertisedChannels = 8;
  dolbyMask = 3;
  assert(service.RequestRefresh());
  Ready(service);
  for (const std::string difference : {"", "audiooutput.channels", "audiooutput.samplerate",
         "audiooutput.passthrough", "audiooutput.ps5transcode", ids[0], "disabled"})
  {
    auto configured = Settings();
    CAudioSettingsPS5 bridge(service, configured);
    assert(bridge.Initialize());
    bridge.OnSettingAction(configured->GetSetting("audiooutput.ps5autoconfigure"));
    assert(dialogs.back().id == 41037);
    for (const char* id : {"audiooutput.audiodevice", "audiooutput.passthroughdevice"})
      configured->SetString(id, "PS5:main|PlayStation 5");
    if (difference == "audiooutput.channels" || difference == "disabled")
      configured->SetInt("audiooutput.channels", AE_CH_LAYOUT_2_0);
    else if (difference == "audiooutput.samplerate")
      configured->SetInt(difference, 96000);
    else if (difference == "audiooutput.passthrough" || difference == "audiooutput.ps5transcode")
      configured->SetBool(difference, false);
    else if (difference == ids[0])
      configured->SetInt(difference, 1);
    if (difference == "disabled")
    {
      configured->SetBool("audiooutput.ps5checkstartup", false);
      assert(configured->stored.at("audiooutput.ps5checkstartup") == false);
    }
    std::map<std::string, std::string> before;
    for (const auto& [id, setting] : configured->values)
      before[id] = setting->ToString();
    const auto saves = configured->saves;
    const auto writes = configured->writes;
    const auto queriesBefore = queries.load();
    const auto changes = CServiceBroker::GetActiveAE()->changes;
    const auto notifications = startupNotifications.size();
    bridge.CheckStartupConfiguration();
    const bool mismatch = !difference.empty() && difference != "disabled";
    assert(startupNotifications.size() == notifications + mismatch);
    if (mismatch)
      assert(startupNotifications.back() == "41041");
    bridge.CheckStartupConfiguration();
    assert(startupNotifications.size() == notifications + mismatch);
    assert(configured->saves == saves && configured->writes == writes);
    assert(queries == queriesBefore && CServiceBroker::GetActiveAE()->changes == changes);
    for (const auto& [id, setting] : configured->values)
      assert(setting->ToString() == before.at(id));
  }
  advertisedChannels = 0;
  assert(service.RequestRefresh());
  Ready(service);
  {
    auto configured = Settings();
    CAudioSettingsPS5 bridge(service, configured);
    assert(bridge.Initialize());
    const auto saves = configured->saves;
    const auto notifications = startupNotifications.size();
    bridge.CheckStartupConfiguration();
    bridge.CheckStartupConfiguration();
    assert(startupNotifications.size() == notifications + 1);
    assert(startupNotifications.back() == "41042" && configured->saves == saves);
  }
}
"""


class AudioSettingsTests(unittest.TestCase):
    def test_codec_only_queries_initialize_source_metadata(self):
        source = (ROOT / "xbmc/platform/ps5/audio/AESinkPS5.cpp").read_text()
        policy = re.search(r"info\.m_supportsRaw = (\[\].*?\n  \});", source, re.S)
        self.assertIsNotNone(policy)
        functions = []
        for path, name in (
                ("xbmc/cores/VideoPlayer/AudioSinkAE.cpp", "CAudioSinkAE"),
                ("xbmc/cores/paplayer/VideoPlayerCodec.cpp", "VideoPlayerCodec")):
            player = (ROOT / path).read_text()
            function = re.search(
                r"CAEStreamInfo::DataType " + name + r"::GetPassthroughStreamType\(.*?\n\}",
                player, re.S)
            self.assertIsNotNone(function, name)
            functions.append(function.group())
        harness = r"""
#include "platform/ps5/audio/AudioFormatPS5.h"
#include <cassert>
#include <functional>
using namespace KODI::PLATFORM::PS5;
static_assert([] {
  CAEStreamInfo info;
  return info.m_sampleRate == 0 && info.m_channels == 0;
}());
enum AVCodecID { AV_CODEC_ID_AC3, AV_CODEC_ID_EAC3, AV_CODEC_ID_DTS, AV_CODEC_ID_TRUEHD };
enum { AV_PROFILE_DTS_HD_HRA, AV_PROFILE_DTS_HD_MA,
       AV_PROFILE_DTS_HD_MA_X, AV_PROFILE_DTS_HD_MA_X_IMAX };
struct CPlatformPS5
{
  bool hd = true, core = true;
  AudioPolicyDecision GetAudioPolicyDecision(AudioCodec codec, bool master, bool eligible) const
  {
    const bool supported = codec == AudioCodec::DTSHD ? hd :
                           codec == AudioCodec::DTS ? core : true;
    return EvaluateAudioPolicy(AudioCodecPolicy::AUTO,
                               supported ? AudioCapability::SUPPORTED : AudioCapability::UNSUPPORTED,
                               NativeAudioSupport::VERIFIED, master, eligible);
  }
};
struct CActiveAE
{
  std::function<bool(const AEAudioFormat&)> supportsRaw;
  bool fallback = true;
  bool SupportsRaw(AEAudioFormat& format)
  {
    return format.m_dataFormat == AE_FMT_RAW && format.m_streamInfo.m_sampleRate != 0 &&
           supportsRaw(format);
  }
  bool UsesDtsCoreFallback() const { return fallback; }
};
struct CServiceBroker
{
  static CPlatformPS5& GetPlatform() { static CPlatformPS5 platform; return platform; }
  static CActiveAE* GetActiveAE() { static CActiveAE engine; return &engine; }
};
struct CAudioSinkAE
{
  CAEStreamInfo::DataType GetPassthroughStreamType(AVCodecID, int, int);
};
struct VideoPlayerCodec
{
  CAEStreamInfo::DataType GetPassthroughStreamType(AVCodecID, int, int);
};
PLAYER_FUNCTIONS
int main()
{
  const auto supportsRaw = NATIVE_POLICY;
  for (const auto type : {
      CAEStreamInfo::STREAM_TYPE_AC3, CAEStreamInfo::STREAM_TYPE_EAC3,
      CAEStreamInfo::STREAM_TYPE_DTS_512, CAEStreamInfo::STREAM_TYPE_DTS_1024,
      CAEStreamInfo::STREAM_TYPE_DTS_2048, CAEStreamInfo::STREAM_TYPE_DTSHD_CORE,
      CAEStreamInfo::STREAM_TYPE_TRUEHD, CAEStreamInfo::STREAM_TYPE_DTSHD,
      CAEStreamInfo::STREAM_TYPE_DTSHD_MA})
  {
    AEAudioFormat format;
    assert(format.m_streamInfo.m_sampleRate == 0 && format.m_streamInfo.m_channels == 0);
    format.m_dataFormat = AE_FMT_RAW;
    format.m_streamInfo.m_type = type;
    assert(supportsRaw(format));
    assert(format.m_streamInfo.m_sampleRate == 0 && format.m_streamInfo.m_channels == 0);
  }
  for (const auto type : {CAEStreamInfo::STREAM_TYPE_DTSHD, CAEStreamInfo::STREAM_TYPE_DTSHD_MA})
  {
    AEAudioFormat format;
    format.m_dataFormat = AE_FMT_RAW;
    format.m_streamInfo.m_type = type;
    format.m_streamInfo.m_sampleRate = 48000;
    assert(supportsRaw(format));
    assert(!SelectNativeAudioStreamPS5(format.m_streamInfo));
    assert(format.m_streamInfo.m_dtsPeriod == 0);
    format.m_streamInfo.m_frameSize = 1000;
    assert(!supportsRaw(format));
    format.m_streamInfo.m_dtsPeriod = type == CAEStreamInfo::STREAM_TYPE_DTSHD_MA ? 8192 : 2048;
    assert(supportsRaw(format) && SelectNativeAudioStreamPS5(format.m_streamInfo));
    format.m_streamInfo.m_frameSize = format.m_streamInfo.m_dtsPeriod * 4 - 19;
    assert(!supportsRaw(format));
    format.m_streamInfo.m_frameSize = 0;
    format.m_streamInfo.m_dtsPeriod = 333;
    assert(!supportsRaw(format));
  }
  auto* engine = CServiceBroker::GetActiveAE();
  auto& platform = CServiceBroker::GetPlatform();
  engine->supportsRaw = supportsRaw;
  const auto verify = [&](auto& player)
  {
    for (const int profile : {AV_PROFILE_DTS_HD_HRA, AV_PROFILE_DTS_HD_MA,
                             AV_PROFILE_DTS_HD_MA_X, AV_PROFILE_DTS_HD_MA_X_IMAX})
    {
      const auto expected = profile == AV_PROFILE_DTS_HD_HRA ? CAEStreamInfo::STREAM_TYPE_DTSHD :
                                                             CAEStreamInfo::STREAM_TYPE_DTSHD_MA;
      assert(player.GetPassthroughStreamType(AV_CODEC_ID_DTS, 48000, profile) == expected);
      for (int rate : {0, 44100, 96000, 192000})
        assert(player.GetPassthroughStreamType(AV_CODEC_ID_DTS, rate, profile) ==
               CAEStreamInfo::STREAM_TYPE_NULL);
      platform.hd = false;
      assert(player.GetPassthroughStreamType(AV_CODEC_ID_DTS, 48000, profile) ==
             CAEStreamInfo::STREAM_TYPE_DTSHD_CORE);
      engine->fallback = false;
      assert(player.GetPassthroughStreamType(AV_CODEC_ID_DTS, 48000, profile) ==
             CAEStreamInfo::STREAM_TYPE_NULL);
      engine->fallback = true;
      platform.core = false;
      assert(player.GetPassthroughStreamType(AV_CODEC_ID_DTS, 48000, profile) ==
             CAEStreamInfo::STREAM_TYPE_NULL);
      platform.hd = true;
      assert(player.GetPassthroughStreamType(AV_CODEC_ID_DTS, 48000, profile) == expected);
      platform.core = true;
    }
  };
  CAudioSinkAE video;
  VideoPlayerCodec music;
  verify(video);
  verify(music);
}
""".replace("NATIVE_POLICY", policy.group(1)).replace("PLAYER_FUNCTIONS", "\n".join(functions))
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        with tempfile.TemporaryDirectory() as temporary:
            program = Path(temporary) / "codec-query.cpp"
            output = Path(temporary) / "codec-query"
            program.write_text(harness)
            subprocess.run(
                [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined",
                 "-I" + str(ROOT / "xbmc"), str(program),
                 str(ROOT / "xbmc/platform/ps5/audio/AudioCapabilitiesPS5.cpp"),
                 str(ROOT / "xbmc/cores/AudioEngine/Utils/AEChannelInfo.cpp"),
                 "-o", str(output)], check=True)
            subprocess.run([str(output)], check=True, timeout=20)

    def test_active_ae_policy_eligibility(self):
        source = (ROOT / "xbmc/cores/AudioEngine/Engines/ActiveAE/ActiveAE.cpp").read_text()
        function = re.search(r"bool CActiveAE::SupportsRaw\(.*?\n\}", source, re.S)
        self.assertIsNotNone(function)
        load = re.search(r"void CActiveAE::LoadSettings\(.*?\n\}", source, re.S)
        self.assertIsNotNone(load)
        native = (ROOT / "xbmc/platform/ps5/audio/AudioFormatPS5.h").read_text()
        selector = re.search(
            r"std::optional<NativeAudioStreamSelection> SelectNativeAudioStreamPS5\(.*?\n\}",
            native, re.S)
        self.assertIsNotNone(selector)
        functions = function.group() + "\n" + load.group()
        sink = (ROOT / "xbmc/platform/ps5/audio/AESinkPS5.cpp").read_text()
        policy = re.search(r"info\.m_supportsRaw = (\[\].*?\n  \});", sink, re.S)
        self.assertIsNotNone(policy)
        constants = "\n".join(
            f'static inline const std::string {name} = "{name}";'
            for name in sorted(set(re.findall(r"CSettings::(SETTING_AUDIOOUTPUT_\w+)", functions))))
        harness = r"""
#include "platform/ps5/audio/AudioCapabilitiesPS5.h"
#include "platform/ps5/audio/AudioNativeStreamPS5.h"
#include <cassert>
#include <functional>
#include <memory>
#include <string>
using namespace KODI::PLATFORM::PS5;
enum { AE_CONFIG_FIXED = 1, AE_FMT_RAW = 1, AE_DEVTYPE_IEC958 = 1, AE_CH_LAYOUT_2_0 = 2 };
enum AEQuality { AE_QUALITY_LOW = 20 };
struct CSettings
{
CONSTANTS
  bool master{false}, fixed{false}, legacy{false};
  bool GetBool(const std::string& id)
  { return id == SETTING_AUDIOOUTPUT_PASSTHROUGH ? master : legacy; }
  int GetInt(const std::string& id)
  { return id == SETTING_AUDIOOUTPUT_CONFIG ? (fixed ? AE_CONFIG_FIXED : 0) : 6; }
  std::string GetString(const std::string&) { return "PS5:main"; }
};
struct Component
{
  std::shared_ptr<CSettings> settings = std::make_shared<CSettings>();
  std::shared_ptr<CSettings> GetSettings() { return settings; }
};
struct CPlatform { virtual ~CPlatform() = default; };
struct CPlatformPS5 : CPlatform
{
  CAudioCapabilityStatePS5 state;
  unsigned int GetPcmChannelLimit() const { return pcmChannelLimit; }
  unsigned int pcmChannelLimit{8};
  AudioPolicyDecision GetAudioPolicyDecision(AudioCodec codec, bool master, bool eligible) const
  {
    const auto snapshot = state.Snapshot();
    const auto index = static_cast<std::size_t>(codec);
    return EvaluateAudioPolicy(snapshot.policies[index], snapshot.detected.codecs[index],
                               snapshot.native[index], master, eligible);
  }
};
struct CServiceBroker
{
  static Component* GetSettingsComponent() { static Component component; return &component; }
  static CPlatform& GetPlatform() { static CPlatformPS5 platform; return platform; }
};
struct CAEStreamInfo
{
  enum DataType { STREAM_TYPE_NULL, STREAM_TYPE_AC3, STREAM_TYPE_EAC3,
    STREAM_TYPE_DTS_512, STREAM_TYPE_DTS_1024, STREAM_TYPE_DTS_2048,
    STREAM_TYPE_DTSHD_CORE, STREAM_TYPE_TRUEHD, STREAM_TYPE_DTSHD, STREAM_TYPE_DTSHD_MA };
  DataType m_type{STREAM_TYPE_NULL};
  unsigned int m_sampleRate{48000}, m_dtsPeriod{2048}, m_frameSize{1024};
};
namespace KODI::PLATFORM::PS5
{
struct NativeAudioStreamSelection
{
  AudioCodec codec;
  NativeAudioStreamFormat carrier;
};
SELECTOR
}
struct AEAudioFormat { int m_dataFormat{AE_FMT_RAW}; CAEStreamInfo m_streamInfo; };
struct CAEDeviceInfo
{
  std::function<bool(const AEAudioFormat&)> m_supportsRaw;
  std::string m_transcodeSetting;
  bool m_supportsAudioConfigurationChanges{false};
};
struct CActiveAE
{
  bool m_supportsAudioConfigurationChanges{false};
  struct Sink
  {
    bool raw{false};
    CAEDeviceInfo info;
    Sink()
    {
#ifdef TARGET_PS5
      info.m_supportsRaw = NATIVE_POLICY;
      info.m_transcodeSetting = "audiooutput.ps5transcode";
      info.m_supportsAudioConfigurationChanges = true;
#endif
    }
    const CAEDeviceInfo* GetDeviceInfo(const std::string& device) const
    {
      (void)device;
#ifdef TARGET_PS5
      return device == "PS5:native" ? &info : nullptr;
#else
      return nullptr;
#endif
    }
    bool HasPassthroughDevice() { return raw; }
    int GetDeviceType(const std::string&) { return 0; }
    std::string ValidateOuputDevice(const std::string& device, bool) const
    {
      assert(device == "PS5:main");
      return "PS5:native";
    }
    bool SupportsFormat(const std::string& device, const AEAudioFormat& format)
    {
#ifdef TARGET_PS5
      assert(device == "PS5:native");
      return raw && info.m_supportsRaw(format);
#else
      assert(device == "PS5:main");
      (void)format;
      return raw;
#endif
    }
  } m_sink;
  struct Settings
  {
    bool ac3passthrough{false}, eac3passthrough{false}, dtspassthrough{false},
         truehdpassthrough{false}, dtshdpassthrough{false};
    std::string device, passthroughdevice;
    int config{}, channels{}, samplerate{}, guisoundmode{}, silenceTimeoutMinutes{};
    bool passthrough{}, ac3transcode{}, stereoupmix{}, normalizelevels{}, usesdtscorefallback{},
         streamNoise{}, lowLatencyMode{};
    AEQuality resampleQuality{};
    double atempoThreshold{}, mixSubLevel{};
  } m_settings;
  bool SupportsRaw(AEAudioFormat&);
  void LoadSettings();
  bool IsSettingVisible(const std::string&) { return true; }
};
FUNCTIONS
int main()
{
  CActiveAE ae;
  auto settings = CServiceBroker::GetSettingsComponent()->GetSettings();
  auto& platform = static_cast<CPlatformPS5&>(CServiceBroker::GetPlatform());
  const std::pair<CAEStreamInfo::DataType, AudioCodec> streams[] = {
    {CAEStreamInfo::STREAM_TYPE_AC3, AudioCodec::AC3},
    {CAEStreamInfo::STREAM_TYPE_EAC3, AudioCodec::EAC3},
    {CAEStreamInfo::STREAM_TYPE_DTS_512, AudioCodec::DTS},
    {CAEStreamInfo::STREAM_TYPE_DTS_1024, AudioCodec::DTS},
    {CAEStreamInfo::STREAM_TYPE_DTS_2048, AudioCodec::DTS},
    {CAEStreamInfo::STREAM_TYPE_DTSHD_CORE, AudioCodec::DTS},
    {CAEStreamInfo::STREAM_TYPE_TRUEHD, AudioCodec::TRUEHD},
    {CAEStreamInfo::STREAM_TYPE_DTSHD, AudioCodec::DTSHD},
    {CAEStreamInfo::STREAM_TYPE_DTSHD_MA, AudioCodec::DTSHD}};
  for (const auto& [stream, codec] : streams)
    for (const auto policy : {AudioCodecPolicy::AUTO, AudioCodecPolicy::FORCE_ON,
                              AudioCodecPolicy::FORCE_OFF})
      for (const auto detected : {AudioCapability::UNKNOWN, AudioCapability::UNSUPPORTED,
                                   AudioCapability::SUPPORTED})
        for (const auto native : {NativeAudioSupport::UNAVAILABLE, NativeAudioSupport::FAILED,
                                  NativeAudioSupport::VERIFIED})
          for (bool master : {false, true})
            for (bool fixed : {false, true})
              for (bool raw : {false, true})
                for (bool sourceRaw : {false, true})
                  for (bool legacy : {false, true})
                  {
                    for (std::size_t index = 0; index < AUDIO_CODEC_COUNT; ++index)
                    {
                      platform.state.SetPolicy(static_cast<AudioCodec>(index), AudioCodecPolicy::FORCE_OFF);
                      platform.state.SetNativeSupport(static_cast<AudioCodec>(index), NativeAudioSupport::UNAVAILABLE);
                    }
                    HdmiAudioCapabilities capabilities;
                    capabilities.valid = true;
                    capabilities.codecs[static_cast<std::size_t>(codec)] = detected;
                    platform.state.CompleteRefresh(platform.state.BeginRefresh(), capabilities);
                    platform.state.SetPolicy(codec, policy);
                    platform.state.SetNativeSupport(codec, native);
                    settings->master = master;
                    settings->fixed = fixed;
                    settings->legacy = legacy;
                    ae.m_sink.raw = raw;
                    ae.LoadSettings();
#ifdef TARGET_PS5
                    assert(ae.m_supportsAudioConfigurationChanges);
#else
                    assert(!ae.m_supportsAudioConfigurationChanges);
#endif
                    assert(ae.m_settings.channels == 6);
#ifdef TARGET_PS5
                    platform.pcmChannelLimit = 2;
                    ae.LoadSettings();
                    assert(ae.m_settings.channels == 6);
                    platform.pcmChannelLimit = 8;
                    ae.LoadSettings();
                    assert(ae.m_settings.channels == 6);
#endif
                    const bool flags[] = {ae.m_settings.ac3passthrough, ae.m_settings.eac3passthrough,
                      ae.m_settings.dtspassthrough, ae.m_settings.truehdpassthrough,
                      ae.m_settings.dtshdpassthrough};
                    for (std::size_t index = 0; index < AUDIO_CODEC_COUNT; ++index)
                    {
#ifdef TARGET_PS5
                      const bool flag = index == static_cast<std::size_t>(codec) &&
                        EvaluateAudioPolicy(policy, detected, native,
                                            master && !fixed && raw, true).enabled;
#else
                      const bool flag = legacy;
#endif
                      assert(flags[index] == flag);
                    }
                    AEAudioFormat format{sourceRaw ? AE_FMT_RAW : 0, {stream}};
#ifdef TARGET_PS5
                    const auto selected = SelectNativeAudioStreamPS5(format.m_streamInfo);
                    const bool expected = raw && !fixed && selected &&
                        selected->carrier.qualified &&
                        EvaluateAudioPolicy(policy, detected, native, master, sourceRaw).enabled;
#else
                    const bool expected = raw && !fixed && master && legacy;
#endif
                    assert(ae.SupportsRaw(format) == expected);
#ifdef TARGET_PS5
                    auto unspecifiedRate = format;
                    unspecifiedRate.m_streamInfo.m_sampleRate = 0;
                    assert(!ae.SupportsRaw(unspecifiedRate));
                    if (expected)
                    {
                      platform.state.SetPolicy(codec, AudioCodecPolicy::FORCE_OFF);
                      assert(!ae.SupportsRaw(format));
                    }
#endif
                  }
  settings->master = true;
  settings->fixed = false;
  ae.m_sink.raw = true;
#ifdef TARGET_PS5
  AEAudioFormat unknown;
  assert(!ae.SupportsRaw(unknown));
#endif
}
""".replace("CONSTANTS", constants).replace("FUNCTIONS", functions).replace(
            "SELECTOR", selector.group()).replace("NATIVE_POLICY", policy.group(1))
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            program = path / "eligibility.cpp"
            program.write_text(harness)
            for ps5 in (False, True):
                output = path / ("eligibility-ps5" if ps5 else "eligibility-generic")
                subprocess.run(
                    [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                     "-fsanitize=address,undefined", "-pthread",
                     *(["-DTARGET_PS5"] if ps5 else []),
                     "-I" + str(ROOT / "xbmc"), str(program),
                     str(ROOT / "xbmc/platform/ps5/audio/AudioCapabilitiesPS5.cpp"),
                     "-o", str(output)], check=True)
                subprocess.run([str(output)], check=True, timeout=20)

    def test_master_visibility(self):
        source = (ROOT / "xbmc/cores/AudioEngine/Engines/ActiveAE/ActiveAE.cpp").read_text()
        functions = []
        for name in ("HasStereoAudioChannelCount", "IsSettingVisible"):
            match = re.search(r"bool CActiveAE::" + name + r"\(.*?\n\}", source, re.S)
            self.assertIsNotNone(match, name)
            functions.append(match.group())
        settings = sorted(set(re.findall(r"CSettings::(SETTING_AUDIOOUTPUT_\w+)",
                                         "\n".join(functions))))
        constants = "\n".join('static inline const std::string ' + name + '="' + name + '";'
                              for name in settings)
        harness = r"""
#include <cassert>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>
enum { AE_CONFIG_FIXED = 2, AE_CH_LAYOUT_2_0 = 2, AE_CH_LAYOUT_5_1 = 6,
       AE_DEVTYPE_IEC958 = 1, AE_FMT_RAW = 1 };
class CSettings
{
public:
CONSTANTS
  std::map<std::string, int> values;
  int GetInt(const std::string& id) { return values[id]; }
  bool GetBool(const std::string& id) { return values[id] != 0; }
  std::string GetString(const std::string&) { return "Default"; }
};
struct Component
{
  std::shared_ptr<CSettings> settings = std::make_shared<CSettings>();
  std::shared_ptr<CSettings> GetSettings() { return settings; }
};
struct CServiceBroker
{
  static Component* GetSettingsComponent() { static Component component; return &component; }
};
struct CAEStreamInfo
{
  enum { STREAM_TYPE_DTS_512, STREAM_TYPE_TRUEHD, STREAM_TYPE_DTSHD, STREAM_TYPE_EAC3 };
  int m_type{}, m_sampleRate{};
};
struct AEAudioFormat
{
  int m_dataFormat{}, m_sampleRate{};
  CAEStreamInfo m_streamInfo;
};
struct Sink
{
  struct DeviceInfo
  {
    std::function<bool(const AEAudioFormat&)> m_supportsRaw;
    std::vector<int> m_transcodeFormats;
    std::string m_transcodeSetting;
  } info;
  const DeviceInfo* GetDeviceInfo(const std::string&) const
  {
#ifdef TARGET_PS5
    return &info;
#else
    return nullptr;
#endif
  }
  bool raw{false};
  int type{0};
  bool HasPassthroughDevice() { return raw; }
  int GetDeviceType(const std::string&) { return type; }
  bool SupportsFormat(const std::string&, const AEAudioFormat&) { return raw; }
};
struct CActiveAE
{
  Sink m_sink;
  struct AudioSettings { int config; bool passthrough; std::string passthroughdevice; };
  bool SelectTranscodeFormat(const AudioSettings& settings, AEAudioFormat&) {
    return settings.passthrough && settings.config != AE_CONFIG_FIXED && m_sink.raw;
  }
  bool HasStereoAudioChannelCount();
  bool IsSettingVisible(const std::string&);
};
FUNCTIONS
int main()
{
  CActiveAE ae;
  ae.m_sink.info.m_supportsRaw = [](const AEAudioFormat&) { return true; };
  ae.m_sink.info.m_transcodeFormats = {1, 2};
  ae.m_sink.info.m_transcodeSetting = "audiooutput.ps5transcode";
  auto settings = CServiceBroker::GetSettingsComponent()->GetSettings();
  for (bool raw : {false, true})
    for (bool fixed : {false, true})
      for (bool enabled : {false, true})
        for (int channels : {2, 6, 8})
        {
          ae.m_sink.raw = raw;
          settings->values[CSettings::SETTING_AUDIOOUTPUT_CONFIG] = fixed ? AE_CONFIG_FIXED : 0;
          settings->values[CSettings::SETTING_AUDIOOUTPUT_PASSTHROUGH] = enabled;
          settings->values[CSettings::SETTING_AUDIOOUTPUT_CHANNELS] = channels;
#ifdef TARGET_PS5
          const bool visible = !fixed;
          const bool effectivePassthrough = enabled && raw && !fixed;
#else
          const bool visible = raw && !fixed;
          const bool effectivePassthrough = enabled && !fixed;
#endif
          assert(ae.IsSettingVisible(CSettings::SETTING_AUDIOOUTPUT_PASSTHROUGH) == visible);
          assert(ae.HasStereoAudioChannelCount() == (channels == 2 && !effectivePassthrough));
          assert(ae.IsSettingVisible(CSettings::SETTING_AUDIOOUTPUT_EAC3PASSTHROUGH) ==
                 (raw && !fixed));
          assert(!ae.IsSettingVisible("unknown"));
        }
}
""".replace("CONSTANTS", constants).replace("FUNCTIONS", "\n".join(functions))
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            program = path / "master.cpp"
            program.write_text(harness)
            for ps5 in (False, True):
                output = path / ("master-ps5" if ps5 else "master-generic")
                subprocess.run([compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                                "-fsanitize=address,undefined",
                                *(["-DTARGET_PS5"] if ps5 else []),
                                str(program), "-o", str(output)], check=True)
                subprocess.run([str(output)], check=True, timeout=15)

    def test_policy_bridge(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            fixtures = {
                **{name: text for name, text in importlib.import_module(
                    "test-audio-native-sink").STUBS.items()
                   if name.startswith(("cores/", "libavutil/"))},
                "cores/FFmpeg.h": """#pragma once
enum {AV_CODEC_ID_AC3,AV_CODEC_ID_EAC3};
inline bool ac3EncoderAvailable = true, eac3EncoderAvailable = true;
inline const void* avcodec_find_encoder(int codec) {
  return (codec == AV_CODEC_ID_AC3 ? ac3EncoderAvailable : eac3EncoderAvailable)
      ? reinterpret_cast<const void*>(1) : nullptr;
}
""",
                "dialogs/GUIDialogYesNo.h": """#pragma once
#include "messaging/helpers/DialogOKHelper.h"
#include <functional>
inline bool confirm = true;
inline std::function<void()> duringDialog;
inline std::string lastPreview;
struct CGUIDialogYesNo {
 static bool ShowAndGetInput(const CVariant&,const CVariant& text) {
   lastPreview = text.text;
   if(duringDialog) duringDialog(); return confirm;
 }
};
""",
                "dialogs/GUIDialogKaiToast.h": """#pragma once
#include <string>
#include <vector>
inline std::vector<std::string> startupNotifications;
struct CGUIDialogKaiToast {
 enum eMessageType { Warning };
 static void QueueNotification(eMessageType, const std::string&, const std::string& message,
                               unsigned int) {
   startupNotifications.push_back(message);
 }
};
""",
                "settings/Settings.h": SETTINGS,
                "settings/lib/Setting.h": '#include "settings/Settings.h"\n',
                "settings/lib/SettingsManager.h": '#include "settings/Settings.h"\n',
                "ServiceBroker.h": RESOURCES,
                "resources/LocalizeStrings.h": '#include "ServiceBroker.h"\n',
                "resources/ResourcesComponent.h": '#include "ServiceBroker.h"\n',
                "messaging/helpers/DialogOKHelper.h": DIALOG,
                "utils/StringUtils.h": FORMAT,
                "utils/log.h": LOG,
                "audio-settings.cpp": HARNESS,
            }
            for name, text in fixtures.items():
                target = path / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            output = path / "audio-settings"
            sources = ["AudioSettingsPS5.cpp", "AudioCapabilityServicePS5.cpp",
                       "AudioCapabilitiesPS5.cpp"]
            subprocess.run(
                [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                 "-Wno-unused-parameter", "-pthread",
                 "-fsanitize=address,undefined", "-g", "-I" + str(path),
                 "-I" + str(ROOT / "xbmc"), str(path / "audio-settings.cpp"),
                 *[str(ROOT / "xbmc/platform/ps5/audio" / name) for name in sources],
                 str(ROOT / "xbmc/cores/AudioEngine/Utils/AEChannelInfo.cpp"),
                 "-o", str(output)], check=True)
            subprocess.run([str(output)], check=True, timeout=15)

    def test_settings_and_localization(self):
        overlay = ET.parse(ROOT / "system/settings/ps5.xml").getroot()
        base = ET.parse(ROOT / "system/settings/settings.xml").getroot()
        self.assertIsNotNone(base.find("./section[@id='system']/category[@id='audio']"))
        settings = overlay.findall(".//setting")
        ids = [setting.attrib["id"] for setting in settings]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sum(id.startswith("audiooutput.ps5") for id in ids), 11)
        for id in ("audiooutput.ps5autoconfigure", "audiooutput.ps5checkstartup"):
            self.assertEqual(overlay.findtext(".//setting[@id='" + id + "']/level"), "0")
        self.assertEqual(overlay.findtext(
            ".//setting[@id='audiooutput.ps5checkstartup']/default"), "true")
        inherited = overlay.findall("./section/category/group[@id='3']/setting")
        self.assertEqual(len(inherited), 8)
        for setting in inherited:
            self.assertIsNotNone(base.find(".//setting[@id='" + setting.attrib["id"] + "']"))
            self.assertIsNone(setting.find("default"))
            if setting.attrib["id"] == "audiooutput.passthrough":
                self.assertEqual(setting.attrib["help"], "41022")
                self.assertIsNone(setting.find("visible"))
            else:
                self.assertEqual(setting.findtext("visible"), "false")
        for setting in settings:
            if not setting.attrib["id"].endswith("policy"):
                continue
            self.assertEqual(setting.attrib["type"], "integer")
            self.assertEqual(setting.findtext("default"), "0")
            self.assertEqual([option.text for option in setting.findall("./constraints/options/option")],
                             ["0", "1", "2"])
        po = (ROOT / "addons/resource.language.en_gb/resources/strings.po").read_text()
        entries = re.findall(r'msgctxt "#(\d+)"\nmsgid ("(?:[^"\\]|\\.)*")', po)
        labels = {}
        for id, text in entries:
            if 41000 <= int(id) <= 41042 or id == "16316":
                self.assertNotIn(id, labels)
                labels[id] = json.loads(text)
        self.assertEqual(labels["16316"], "Auto")
        for element in overlay.iter():
            for attribute in ("label", "help"):
                if attribute in element.attrib:
                    self.assertIn(element.attrib[attribute], labels)
        self.assertEqual(set(re.findall(r"\{(\d+)\}", labels["41012"])), {"0", "1"})
        self.assertEqual(set(re.findall(r"\{(\d+)\}", labels["41017"])), {"0", "1", "2"})
        self.assertEqual(labels["41017"], "{0}: {1}; {2}")
        self.assertEqual(labels["41023"], "Supported")
        self.assertEqual(labels["41024"], "Not supported")
        self.assertEqual(labels["41025"], "Unknown")
        self.assertEqual(set(re.findall(r"\{(\d+)\}", labels["41033"])),
                         {str(index) for index in range(7)})
        self.assertEqual(labels["41038"], "Enabling transcoding may result in audible audio delays. "
                         "This can be managed by defining audio offsets.")
        self.assertEqual(len(labels), 44)


if __name__ == "__main__":
    unittest.main()
