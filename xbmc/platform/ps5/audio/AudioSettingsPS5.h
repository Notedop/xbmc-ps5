/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once

#include "settings/lib/ISettingCallback.h"
#include "settings/lib/ISettingsHandler.h"

#include <memory>

class CSettings;

namespace KODI::PLATFORM::PS5
{
class CAudioCapabilityServicePS5;

class CAudioSettingsPS5 : public ISettingCallback, public ISettingsHandler
{
public:
  CAudioSettingsPS5(CAudioCapabilityServicePS5& service, std::shared_ptr<CSettings> settings);
  ~CAudioSettingsPS5() override;
  bool Initialize();
  void CheckStartupConfiguration();
  void OnSettingsLoaded() override;
  void OnSettingsUnloaded() override;
  void OnSettingChanged(const std::shared_ptr<const CSetting>& setting) override;
  void OnSettingAction(const std::shared_ptr<const CSetting>& setting) override;

private:
  bool LoadPolicies();
  void SaveSetting(const CSetting& setting, int value);
  void ShowStatus() const;
  bool MigrateSettings();
  void AutoConfigure();
  void WarnPcmConfiguration() const;

  CAudioCapabilityServicePS5& m_service;
  std::shared_ptr<CSettings> m_settings;
  bool m_registered{false};
  bool m_applying{false};
  bool m_startupChecked{false};
};
} // namespace KODI::PLATFORM::PS5
