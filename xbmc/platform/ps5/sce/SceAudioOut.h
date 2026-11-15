/*
 *  Copyright (C) 2026 Team Kodi
 *  This file is part of Kodi - https://kodi.tv
 *
 *  SPDX-License-Identifier: GPL-2.0-or-later
 *  See LICENSES/README.md for more information.
 */

#pragma once

/*
 * Clean-room declarations for the PS5 audio output library (libSceAudioOut).
 * Behaviour, as observed by the public PS5 SDL backend
 * (github.com/ps5-payload-dev/SDL, src/audio/ps5):
 *   - the port runs at 48 kHz; `len` is frames per sceAudioOutOutput() call
 *     and must be one of 256, 512, 768, 1024, 1280, 1536, 1792, 2048;
 *   - sceAudioOutOutput() waits for queue capacity and provides event-driven
 *     pacing. It need not wait for every previously submitted block;
 *   - on firmware 9.40 a null buffer follows that same capacity wait without
 *     submitting data. It is not proof that the queue or downstream output is empty.
 */

#include <cstdint>

extern "C"
{
  int32_t sceAudioOutInit(void);
  int32_t sceAudioOutSysGetHdmiMonitorInfo(int32_t selector, void* info, uint32_t size);
  int32_t sceAudioOutSysOpen(int32_t userId, uint32_t mode);
  int32_t sceAudioOutSysClose(int32_t handle);
  int32_t sceAudioOutSysConfigureOutput(int32_t selector,
                                       uint32_t flags,
                                       uint32_t mode,
                                       uint8_t policy,
                                       void* auxiliary);
  int32_t sceAudioOutOpen(int32_t userId,
                          int32_t type,
                          int32_t index,
                          uint32_t len,
                          uint32_t freq,
                          uint32_t param);
  int32_t sceAudioOutOutput(int32_t handle, const void* buffer);
  // flag: one bit per channel (L, R, C, LFE, LS, RS, LE, RE); vol: 8 entries
  int32_t sceAudioOutSetVolume(int32_t handle, int32_t flag, int32_t* vol);
  int32_t sceAudioOutClose(int32_t handle);
}

namespace KODI::PLATFORM::PS5
{

constexpr int32_t AUDIO_OUT_PORT_TYPE_MAIN = 0;
// Open the port on behalf of the system user so no login is required.
constexpr int32_t AUDIO_OUT_USER_ID_SYSTEM = 0xFF;

// `param` values for sceAudioOutOpen() (PS4 numbering; stereo verified by the
// SDL port; EVO Player reports S16 8-channel tests on firmware 12.70).
constexpr uint32_t AUDIO_OUT_FORMAT_S16_MONO = 0;
constexpr uint32_t AUDIO_OUT_FORMAT_S16_STEREO = 1;
constexpr uint32_t AUDIO_OUT_FORMAT_S16_8CH = 2;
constexpr uint32_t AUDIO_OUT_FORMAT_FLOAT_MONO = 3;
constexpr uint32_t AUDIO_OUT_FORMAT_FLOAT_STEREO = 4;
constexpr uint32_t AUDIO_OUT_FORMAT_FLOAT_8CH = 5;
// The PCM sink uses FL FR FC LFE BL BR SL SR; physical routing is chain-dependent.

constexpr uint32_t AUDIO_OUT_SAMPLE_RATE = 48000;
// the other rate the port accepts (BlackBearReloaded's audio research)
constexpr uint32_t AUDIO_OUT_SAMPLE_RATE_HIGH = 192000;
constexpr int32_t AUDIO_OUT_VOLUME_0DB = 0x8000;
constexpr int32_t AUDIO_OUT_VOLUME_ALL_CHANNELS = 0xff;

} // namespace KODI::PLATFORM::PS5
