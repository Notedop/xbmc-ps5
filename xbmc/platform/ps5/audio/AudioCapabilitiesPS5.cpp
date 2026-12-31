/*
 *  Copyright (C) 2026 Team Kodi
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "AudioCapabilitiesPS5.h"

#include <algorithm>
#include <utility>

namespace KODI::PLATFORM::PS5
{
namespace
{
HdmiAudioCapabilities Unknown(std::string reason)
{
  HdmiAudioCapabilities result;
  result.reason = std::move(reason);
  return result;
}

bool ValidCodec(AudioCodec codec)
{
  return static_cast<std::size_t>(codec) < AUDIO_CODEC_COUNT;
}

} // namespace

unsigned int GetPcmChannelLimitPS5(const HdmiAudioCapabilities& capabilities)
{
  unsigned int channels = 2;
  if (capabilities.valid)
  {
    for (const auto& descriptor : capabilities.descriptors)
      if (descriptor.format == 1 && (descriptor.sampleRates & 0x04) != 0)
        channels = std::max(channels, static_cast<unsigned int>(descriptor.channels));
  }
  return channels;
}

HdmiAudioCapabilities ParseAudioDescriptors(std::span<const uint8_t> data, bool complete)
{
  if (!complete)
    return Unknown("Incomplete HDMI audio descriptors");
  if (data.size() % 3 != 0)
    return Unknown("Truncated HDMI short audio descriptor");

  HdmiAudioCapabilities result;
  result.valid = true;
  result.reason.clear();
  result.codecs.fill(AudioCapability::UNSUPPORTED);
  bool extendedFormat = false;
  for (std::size_t offset = 0; offset < data.size(); offset += 3)
  {
    AudioDescriptor descriptor;
    descriptor.format = (data[offset] >> 3) & 0x0f;
    descriptor.channels = (data[offset] & 0x07) + 1;
    descriptor.sampleRates = data[offset + 1];
    descriptor.detail = data[offset + 2];
    if ((data[offset] & 0x80) != 0 || descriptor.format == 0 ||
        (descriptor.sampleRates & 0x80) != 0 || descriptor.sampleRates == 0)
      return Unknown("Invalid HDMI short audio descriptor");
    if (descriptor.format == 1 &&
        ((descriptor.detail & 0x07) == 0 || (descriptor.detail & 0xf8) != 0))
      return Unknown("PCM descriptor has invalid supported sample widths");

    result.descriptors.push_back(descriptor);
    switch (descriptor.format)
    {
      case 2:
        result.codecs[static_cast<std::size_t>(AudioCodec::AC3)] = AudioCapability::SUPPORTED;
        break;
      case 7:
        result.codecs[static_cast<std::size_t>(AudioCodec::DTS)] = AudioCapability::SUPPORTED;
        break;
      case 10:
        result.codecs[static_cast<std::size_t>(AudioCodec::EAC3)] = AudioCapability::SUPPORTED;
        break;
      case 11:
        result.codecs[static_cast<std::size_t>(AudioCodec::DTSHD)] = AudioCapability::SUPPORTED;
        break;
      case 12:
        // MAT's detail bits add PCM/object features; TrueHD is the baseline.
        result.codecs[static_cast<std::size_t>(AudioCodec::TRUEHD)] = AudioCapability::SUPPORTED;
        break;
      case 15:
        extendedFormat = true;
        break;
      default:
        break;
    }
  }
  if (extendedFormat)
  {
    for (auto& capability : result.codecs)
      if (capability == AudioCapability::UNSUPPORTED)
        capability = AudioCapability::UNKNOWN;
    result.reason = "Extended HDMI audio format requires capability interpretation";
  }
  return result;
}

HdmiAudioCapabilities ParseEdidAudioCapabilities(std::span<const uint8_t> data)
{
  constexpr std::size_t blockSize = 128;
  constexpr std::array<uint8_t, 8> header{0, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0};
  if (data.size() < blockSize)
    return Unknown("Truncated EDID base block");
  if (!std::ranges::equal(data.first(header.size()), header))
    return Unknown("Invalid EDID header");
  if (data[18] != 1 || data[19] < 3 || data[19] > 4)
    return Unknown("Unsupported EDID version");
  if ((data[20] & 0x80) == 0)
    return Unknown("EDID does not describe a digital display");

  const std::size_t blockCount = static_cast<std::size_t>(data[126]) + 1;
  if (data.size() < blockCount * blockSize)
    return Unknown("Truncated advertised EDID extensions");
  for (std::size_t index = 0; index < blockCount; ++index)
  {
    unsigned int sum = 0;
    for (const uint8_t byte : data.subspan(index * blockSize, blockSize))
      sum += byte;
    if ((sum & 0xff) != 0)
      return Unknown("EDID block checksum failed");
  }

  std::vector<uint8_t> descriptors;
  bool hasCta = false;
  for (std::size_t index = 1; index < blockCount; ++index)
  {
    const auto block = data.subspan(index * blockSize, blockSize);
    if (block[0] == 0xf0)
    {
      if (index != 1 && index != 128)
        return Unknown("EDID block map is in an invalid position");
      for (std::size_t entry = 1; entry < 127 && index + entry < blockCount; ++entry)
        if (block[entry] != data[(index + entry) * blockSize])
          return Unknown("EDID block map does not match advertised extensions");
      continue;
    }
    if (block[0] != 2 || block[1] != 3)
      return Unknown("EDID extension requires additional audio interpretation");
    hasCta = true;
    const std::size_t end = block[2];
    if (end != 0 && (end < 4 || end > 127))
      return Unknown("Invalid CTA data-block boundary");
    if ((block[3] & 0x40) != 0)
    {
      // CTA Basic Audio guarantees stereo 16-bit PCM at 32/44.1/48 kHz.
      constexpr std::array<uint8_t, 3> basicAudio{0x09, 0x07, 0x01};
      descriptors.insert(descriptors.end(), basicAudio.begin(), basicAudio.end());
    }
    for (std::size_t offset = 4; offset < end;)
    {
      const uint8_t tag = block[offset++];
      if (tag == 0)
      {
        if (!std::ranges::all_of(block.subspan(offset, end - offset),
                                [](uint8_t byte) { return byte == 0; }))
          return Unknown("Invalid CTA data-block padding");
        break;
      }
      const std::size_t length = tag & 0x1f;
      if (length > end - offset)
        return Unknown("CTA data block extends beyond its boundary");
      const auto payload = block.subspan(offset, length);
      if ((tag >> 5) == 0 || (tag >> 5) == 6)
        return Unknown("Reserved CTA data-block tag requires interpretation");
      if ((tag >> 5) == 1)
      {
        if (length == 0 || length % 3 != 0)
          return Unknown("Invalid CTA audio data-block length");
        descriptors.insert(descriptors.end(), payload.begin(), payload.end());
      }
      else if ((tag >> 5) == 7)
      {
        if (payload.empty())
          return Unknown("CTA extended data block has no extended tag");
        if (payload[0] == 0x11 || payload[0] == 0x12)
          return Unknown("CTA extended audio block requires capability interpretation");
        if (payload[0] == 0x78)
          return Unknown("CTA extension-count override requires complete EDID acquisition");
      }
      offset += length;
    }
  }
  if (!hasCta)
    return Unknown("EDID contains no supported CTA audio extension");
  return ParseAudioDescriptors(descriptors, true);
}

HdmiAudioCapabilities ParseAvSettingEdidAudioCapabilities(std::span<const uint8_t> data)
{
  constexpr std::size_t blockSize = 128;
  constexpr std::size_t maximumBlocks = 4;
  if (data.size() != 1 + maximumBlocks * blockSize)
    return Unknown("Invalid AvSetting EDID envelope size");
  const std::size_t blockCount = data[0];
  if (blockCount == 0)
    return Unknown("AvSetting returned no EDID blocks");
  if (blockCount > maximumBlocks)
    return Unknown("Invalid AvSetting EDID block count");
  const auto edid = data.subspan(1, blockCount * blockSize);
  if (edid[0] != 0x01)
    return ParseEdidAudioCapabilities(edid);

  // Firmware 9.40 includes its HDCP 2.2 marker in the native block's checksum.
  unsigned int checksum = 0;
  for (const uint8_t byte : edid.first(blockSize))
    checksum += byte;
  if ((checksum & 0xff) != 0)
    return Unknown("Native AvSetting EDID base-block checksum failed");

  std::array<uint8_t, maximumBlocks * blockSize> normalized{};
  std::ranges::copy(edid, normalized.begin());
  normalized[0] = 0;
  normalized[blockSize - 1] = static_cast<uint8_t>(normalized[blockSize - 1] + 1);
  return ParseEdidAudioCapabilities(std::span(normalized).first(edid.size()));
}

HdmiAudioCapabilities ParseNativeAudioMonitorCapabilities(
    std::span<const std::array<uint8_t, 8>> records)
{
  constexpr std::size_t maximumRecords = 16;
  if (records.empty() || records.size() > maximumRecords)
    return Unknown("Native HDMI audio descriptor count is unavailable or invalid");

  std::vector<uint8_t> descriptors;
  descriptors.reserve(records.size() * 3);
  for (const auto& record : records)
  {
    // Native fields are coding byte, channel byte, detail uint16 and rate-mask uint32.
    if (record[0] == 0 || record[0] > 15 || record[1] == 0 || record[1] > 8 ||
        record[3] != 0 || record[5] != 0 || record[6] != 0 || record[7] != 0)
      return Unknown("Native HDMI audio descriptor cannot be represented as a CTA descriptor");
    descriptors.push_back(static_cast<uint8_t>((record[0] << 3) | (record[1] - 1)));
    descriptors.push_back(record[4]);
    descriptors.push_back(record[2]);
  }
  auto result = ParseAudioDescriptors(descriptors, true);
  if (result.valid && records.size() == maximumRecords)
  {
    // The native consumer caps its list at sixteen; absence need not mean unsupported.
    for (auto& capability : result.codecs)
      if (capability == AudioCapability::UNSUPPORTED)
        capability = AudioCapability::UNKNOWN;
    result.reason = "Native HDMI audio descriptor capacity reached; missing codecs are unknown";
  }
  return result;
}

AudioPolicyDecision EvaluateAudioPolicy(AudioCodecPolicy policy,
                                       AudioCapability capability,
                                       NativeAudioSupport native,
                                       bool globalPassthrough,
                                       bool sourceEligible)
{
  if (!globalPassthrough)
    return {false, AudioPolicyReason::GLOBAL_DISABLED};
  if (!sourceEligible)
    return {false, AudioPolicyReason::SOURCE_INELIGIBLE};
  if (policy != AudioCodecPolicy::AUTO && policy != AudioCodecPolicy::FORCE_ON &&
      policy != AudioCodecPolicy::FORCE_OFF)
    return {false, AudioPolicyReason::INVALID_POLICY};
  if (native == NativeAudioSupport::FAILED)
    return {false, AudioPolicyReason::NATIVE_FAILED};
  if (native != NativeAudioSupport::VERIFIED)
    return {false, AudioPolicyReason::NATIVE_UNAVAILABLE};
  if (policy == AudioCodecPolicy::FORCE_OFF)
    return {false, AudioPolicyReason::FORCED_OFF};
  if (policy == AudioCodecPolicy::FORCE_ON)
    return {true, AudioPolicyReason::DETECTION_OVERRIDE};
  if (capability == AudioCapability::SUPPORTED)
    return {true, AudioPolicyReason::ENABLED};
  if (capability == AudioCapability::UNSUPPORTED)
    return {false, AudioPolicyReason::RECEIVER_UNSUPPORTED};
  return {false, AudioPolicyReason::DETECTION_UNKNOWN};
}

CAudioCapabilityStatePS5::CAudioCapabilityStatePS5()
{
  m_state.detected = Unknown("HDMI audio capabilities have not been detected");
}

AudioCapabilitySnapshot CAudioCapabilityStatePS5::Snapshot() const
{
  std::lock_guard lock(m_mutex);
  return m_state;
}

AudioCapabilityRefresh CAudioCapabilityStatePS5::BeginRefresh()
{
  std::lock_guard lock(m_mutex);
  ++m_state.request;
  m_state.refreshing = true;
  return {m_state.generation, m_state.request};
}

AudioCapabilityUpdate CAudioCapabilityStatePS5::CompleteRefresh(
    AudioCapabilityRefresh token, HdmiAudioCapabilities result)
{
  std::lock_guard lock(m_mutex);
  if (!m_state.refreshing || token.generation != m_state.generation ||
      token.request != m_state.request)
    return AudioCapabilityUpdate::STALE;

  m_state.refreshing = false;
  if (result.valid)
    m_state.lastSuccessful = result;
  else
    result = Unknown(result.reason.empty() ? "HDMI audio capability query failed" : result.reason);
  m_state.detected = std::move(result);
  return AudioCapabilityUpdate::APPLIED;
}

void CAudioCapabilityStatePS5::InvalidateConnection()
{
  std::lock_guard lock(m_mutex);
  ++m_state.generation;
  m_state.refreshing = false;
  m_state.detected = Unknown("HDMI connection changed; capability detection required");
}

AudioCapabilitySettingResult CAudioCapabilityStatePS5::SetPolicy(AudioCodec codec,
                                                               AudioCodecPolicy policy)
{
  if (!ValidCodec(codec))
    return AudioCapabilitySettingResult::INVALID_CODEC;
  if (policy != AudioCodecPolicy::AUTO && policy != AudioCodecPolicy::FORCE_ON &&
      policy != AudioCodecPolicy::FORCE_OFF)
    return AudioCapabilitySettingResult::INVALID_POLICY;
  std::lock_guard lock(m_mutex);
  m_state.policies[static_cast<std::size_t>(codec)] = policy;
  return AudioCapabilitySettingResult::APPLIED;
}

AudioCapabilitySettingResult CAudioCapabilityStatePS5::SetPolicies(
    const std::array<AudioCodecPolicy, AUDIO_CODEC_COUNT>& policies)
{
  for (const auto policy : policies)
    if (policy != AudioCodecPolicy::AUTO && policy != AudioCodecPolicy::FORCE_ON &&
        policy != AudioCodecPolicy::FORCE_OFF)
      return AudioCapabilitySettingResult::INVALID_POLICY;
  std::lock_guard lock(m_mutex);
  m_state.policies = policies;
  return AudioCapabilitySettingResult::APPLIED;
}

AudioCapabilitySettingResult CAudioCapabilityStatePS5::SetNativeSupport(
    AudioCodec codec, NativeAudioSupport support)
{
  if (!ValidCodec(codec))
    return AudioCapabilitySettingResult::INVALID_CODEC;
  if (support != NativeAudioSupport::UNAVAILABLE && support != NativeAudioSupport::VERIFIED &&
      support != NativeAudioSupport::FAILED)
    return AudioCapabilitySettingResult::INVALID_NATIVE_SUPPORT;
  std::lock_guard lock(m_mutex);
  m_state.native[static_cast<std::size_t>(codec)] = support;
  return AudioCapabilitySettingResult::APPLIED;
}
} // namespace KODI::PLATFORM::PS5
