/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once

#include <cstdint>

extern "C"
{
int32_t sceAvSettingInit(void);
// Firmware 9.40: destination is 0x201 bytes, with returned block count at byte zero.
int32_t sceAvSettingGetHdmiRawEdid(void* destination);
int32_t sceAvSettingGetHdmiConnectDisconnectNum(void* destination, uint8_t reset);
}
