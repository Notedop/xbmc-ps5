/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <optional>
#include <span>
#include <string>
#include <vector>

namespace KODI::PLATFORM::PS5
{
enum class AudioCodec
{
  AC3,
  EAC3,
  DTS,
  TRUEHD,
  DTSHD,
  COUNT
};

constexpr std::size_t AUDIO_CODEC_COUNT = static_cast<std::size_t>(AudioCodec::COUNT);

enum class AudioCapability
{
  UNKNOWN,
  UNSUPPORTED,
  SUPPORTED
};

enum class AudioCodecPolicy
{
  AUTO,
  FORCE_ON,
  FORCE_OFF
};

enum class NativeAudioSupport
{
  UNAVAILABLE,
  VERIFIED,
  FAILED
};

struct AudioDescriptor
{
  uint8_t format{0};
  uint8_t channels{0};
  uint8_t sampleRates{0};
  uint8_t detail{0};
  bool operator==(const AudioDescriptor&) const = default;
};

struct HdmiAudioCapabilities
{
  bool valid{false};
  std::array<AudioCapability, AUDIO_CODEC_COUNT> codecs{};
  std::vector<AudioDescriptor> descriptors;
  std::string reason{"HDMI audio capabilities are unknown"};
};

// Stereo is the safe PCM fallback while current HDMI capabilities are unknown.
unsigned int GetPcmChannelLimitPS5(const HdmiAudioCapabilities& capabilities);

// Accepts a validated CTA short-audio-descriptor payload, not EDID or native monitor structures.
HdmiAudioCapabilities ParseAudioDescriptors(std::span<const uint8_t> data, bool complete);

// Validates raw EDID and extracts CTA audio payloads; native monitor records are not EDID.
HdmiAudioCapabilities ParseEdidAudioCapabilities(std::span<const uint8_t> data);

// Firmware 9.40 AvSetting envelope: block count followed by up to four 128-byte blocks.
// The native 0x01 marker and its verified block checksum are decoded before strict EDID validation.
HdmiAudioCapabilities ParseAvSettingEdidAudioCapabilities(std::span<const uint8_t> data);

// Firmware 9.40 effective HDMI records, not raw EDID or proof of codec delivery.
HdmiAudioCapabilities ParseNativeAudioMonitorCapabilities(
    std::span<const std::array<uint8_t, 8>> records);

enum class AudioPolicyReason
{
  ENABLED,
  DETECTION_OVERRIDE,
  GLOBAL_DISABLED,
  SOURCE_INELIGIBLE,
  NATIVE_UNAVAILABLE,
  NATIVE_FAILED,
  INVALID_POLICY,
  FORCED_OFF,
  DETECTION_UNKNOWN,
  RECEIVER_UNSUPPORTED
};

struct AudioPolicyDecision
{
  bool enabled{false};
  AudioPolicyReason reason{AudioPolicyReason::NATIVE_UNAVAILABLE};
};

AudioPolicyDecision EvaluateAudioPolicy(AudioCodecPolicy policy,
                                       AudioCapability capability,
                                       NativeAudioSupport native,
                                       bool globalPassthrough,
                                       bool sourceEligible);

struct AudioCapabilitySnapshot
{
  uint64_t generation{0};
  uint64_t request{0};
  bool refreshing{false};
  HdmiAudioCapabilities detected;
  std::optional<HdmiAudioCapabilities> lastSuccessful;
  std::array<AudioCodecPolicy, AUDIO_CODEC_COUNT> policies{};
  std::array<NativeAudioSupport, AUDIO_CODEC_COUNT> native{};
};

struct AudioCapabilityRefresh
{
  uint64_t generation;
  uint64_t request;
};

enum class AudioCapabilityUpdate
{
  APPLIED,
  STALE
};

enum class AudioCapabilitySettingResult
{
  APPLIED,
  INVALID_CODEC,
  INVALID_POLICY,
  INVALID_NATIVE_SUPPORT
};

class CAudioCapabilityStatePS5
{
public:
  CAudioCapabilityStatePS5();
  AudioCapabilitySnapshot Snapshot() const;
  AudioCapabilityRefresh BeginRefresh();
  AudioCapabilityUpdate CompleteRefresh(AudioCapabilityRefresh token,
                                       HdmiAudioCapabilities result);
  void InvalidateConnection();
  AudioCapabilitySettingResult SetPolicy(AudioCodec codec, AudioCodecPolicy policy);
  AudioCapabilitySettingResult SetPolicies(
      const std::array<AudioCodecPolicy, AUDIO_CODEC_COUNT>& policies);
  AudioCapabilitySettingResult SetNativeSupport(AudioCodec codec, NativeAudioSupport support);

private:
  mutable std::mutex m_mutex;
  AudioCapabilitySnapshot m_state;
};
} // namespace KODI::PLATFORM::PS5
