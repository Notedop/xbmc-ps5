#!/usr/bin/env python3
"""Exercise PS5 audio capability interpretation, policies and refresh state."""
# SPDX-License-Identifier: GPL-2.0-or-later

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import ps5_test_paths

ROOT = ps5_test_paths.ROOT

HARNESS = r"""
#include "platform/ps5/audio/AudioCapabilitiesPS5.h"
#include <algorithm>
#include <array>
#include <cassert>
#include <initializer_list>
#include <thread>
#include <utility>
using namespace KODI::PLATFORM::PS5;

constexpr std::size_t ac3 = static_cast<std::size_t>(AudioCodec::AC3);
constexpr std::size_t eac3 = static_cast<std::size_t>(AudioCodec::EAC3);
constexpr std::size_t dts = static_cast<std::size_t>(AudioCodec::DTS);
constexpr std::size_t truehd = static_cast<std::size_t>(AudioCodec::TRUEHD);
constexpr std::size_t dtshd = static_cast<std::size_t>(AudioCodec::DTSHD);

void Unknown(const HdmiAudioCapabilities& capabilities)
{
  assert(!capabilities.valid);
  assert(!capabilities.reason.empty());
  assert(capabilities.descriptors.empty());
  for (auto capability : capabilities.codecs)
    assert(capability == AudioCapability::UNKNOWN);
}

void Descriptors()
{
  const std::array<uint8_t, 12> data{
    (1 << 3) | 7, 0x54, 7,
    (2 << 3) | 5, 4, 80,
    (7 << 3) | 5, 4, 192,
    (10 << 3) | 7, 4, 1};
  auto parsed = ParseAudioDescriptors(data, true);
  assert(parsed.valid && parsed.reason.empty() && parsed.descriptors.size() == 4);
  assert(parsed.codecs[ac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[eac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[dts] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[truehd] == AudioCapability::UNSUPPORTED);
  assert(parsed.codecs[dtshd] == AudioCapability::UNSUPPORTED);
  assert(parsed.descriptors[0].channels == 8);
  assert(parsed.descriptors[0].sampleRates == 0x54);
  assert(parsed.descriptors[0].detail == 7);
  assert(GetPcmChannelLimitPS5(parsed) == 8);
  auto pcm = parsed;
  pcm.descriptors[0].channels = 2;
  assert(GetPcmChannelLimitPS5(pcm) == 2);
  pcm.descriptors[0].channels = 8;
  pcm.descriptors[0].sampleRates = 0x10;
  assert(GetPcmChannelLimitPS5(pcm) == 2);
  pcm.descriptors.push_back({1, 6, 4, 7});
  assert(GetPcmChannelLimitPS5(pcm) == 6);
  pcm.valid = false;
  assert(GetPcmChannelLimitPS5(pcm) == 2);
  assert(GetPcmChannelLimitPS5({}) == 2);
  Unknown(ParseAudioDescriptors(data, false));
  for (std::size_t length = 1; length < 3; ++length)
    Unknown(ParseAudioDescriptors(std::span(data).first(length), true));
  auto broken = data;
  broken[10] = 0;
  Unknown(ParseAudioDescriptors(broken, true));
  broken = data;
  broken[0] |= 0x80;
  Unknown(ParseAudioDescriptors(broken, true));
  broken = data;
  broken[1] |= 0x80;
  Unknown(ParseAudioDescriptors(broken, true));
  broken = data;
  broken[2] = 0;
  Unknown(ParseAudioDescriptors(broken, true));
  broken = data;
  broken[2] = 0x80;
  Unknown(ParseAudioDescriptors(broken, true));
  broken = data;
  broken[3] = 0;
  Unknown(ParseAudioDescriptors(broken, true));

  const std::array<uint8_t, 6> hbr{(11 << 3) | 7, 0x7f, 0,
                                 (12 << 3) | 7, 0x7f, 0};
  parsed = ParseAudioDescriptors(hbr, true);
  assert(parsed.valid && parsed.reason.empty());
  assert(parsed.codecs[truehd] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[dtshd] == AudioCapability::SUPPORTED);
  for (uint8_t detail : {0, 1, 2, 3})
    for (uint8_t format : {11, 12})
    {
      const std::array<uint8_t, 3> descriptor{
          static_cast<uint8_t>((format << 3) | 7), 0x54, detail};
      const auto codec = format == 11 ? dtshd : truehd;
      parsed = ParseAudioDescriptors(descriptor, true);
      assert(parsed.valid && parsed.reason.empty());
      assert(parsed.codecs[codec] == AudioCapability::SUPPORTED);
      assert(EvaluateAudioPolicy(AudioCodecPolicy::AUTO, parsed.codecs[codec],
                                 NativeAudioSupport::VERIFIED, true, true).enabled);
      assert(parsed.codecs[format == 11 ? truehd : dtshd] == AudioCapability::UNSUPPORTED);
    }
  const std::array<uint8_t, 6> extended{(2 << 3) | 5, 4, 80,
                                      (15 << 3) | 7, 4, 1};
  parsed = ParseAudioDescriptors(extended, true);
  assert(parsed.valid && !parsed.reason.empty());
  assert(parsed.codecs[ac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[truehd] == AudioCapability::UNKNOWN);
  parsed = ParseAudioDescriptors({}, true);
  assert(parsed.reason.empty());
  for (auto capability : parsed.codecs)
    assert(capability == AudioCapability::UNSUPPORTED);
}

void Policies()
{
  for (auto policy : {AudioCodecPolicy::AUTO, AudioCodecPolicy::FORCE_ON,
                      AudioCodecPolicy::FORCE_OFF})
    for (auto capability : {AudioCapability::UNKNOWN, AudioCapability::UNSUPPORTED,
                            AudioCapability::SUPPORTED})
      for (auto native : {NativeAudioSupport::UNAVAILABLE, NativeAudioSupport::VERIFIED,
                          NativeAudioSupport::FAILED})
        for (bool global : {false, true})
          for (bool eligible : {false, true})
          {
            const auto decision = EvaluateAudioPolicy(policy, capability, native, global, eligible);
            const bool expected = global && eligible && native == NativeAudioSupport::VERIFIED &&
              (policy == AudioCodecPolicy::FORCE_ON ||
               (policy == AudioCodecPolicy::AUTO && capability == AudioCapability::SUPPORTED));
            assert(decision.enabled == expected);
          }
  assert(EvaluateAudioPolicy(AudioCodecPolicy::FORCE_ON, AudioCapability::UNSUPPORTED,
                            NativeAudioSupport::FAILED, true, true).reason ==
         AudioPolicyReason::NATIVE_FAILED);
  assert(EvaluateAudioPolicy(AudioCodecPolicy::FORCE_ON, AudioCapability::UNKNOWN,
                            NativeAudioSupport::VERIFIED, true, true).reason ==
         AudioPolicyReason::DETECTION_OVERRIDE);
  assert(!EvaluateAudioPolicy(static_cast<AudioCodecPolicy>(99), AudioCapability::SUPPORTED,
                              NativeAudioSupport::VERIFIED, true, true).enabled);
}

void Checksum(std::span<uint8_t> block)
{
  assert(block.size() == 128);
  block[127] = 0;
  unsigned int sum = 0;
  for (uint8_t byte : block) sum += byte;
  block[127] = static_cast<uint8_t>(0u - sum);
}

std::vector<uint8_t> Edid(std::initializer_list<uint8_t> blocks)
{
  assert(blocks.size() <= 123);
  std::vector<uint8_t> data(256);
  const std::array<uint8_t, 8> header{0, 255, 255, 255, 255, 255, 255, 0};
  std::copy(header.begin(), header.end(), data.begin());
  data[18] = 1;
  data[19] = 4;
  data[20] = 0x80;
  data[126] = 1;
  data[128] = 2;
  data[129] = 3;
  data[130] = static_cast<uint8_t>(4 + blocks.size());
  std::copy(blocks.begin(), blocks.end(), data.begin() + 132);
  Checksum(std::span(data).first(128));
  Checksum(std::span(data).subspan(128));
  return data;
}

void EdidCapabilities()
{
  auto good = Edid({0x29, (2 << 3) | 5, 4, 80,
                         (7 << 3) | 5, 4, 192,
                         (10 << 3) | 7, 4, 1});
  auto parsed = ParseEdidAudioCapabilities(good);
  assert(parsed.valid && parsed.descriptors.size() == 3);
  assert(parsed.codecs[ac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[dts] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[eac3] == AudioCapability::SUPPORTED);
  const auto hbr = Edid({0x26, (11 << 3) | 7, 0x7e, 1,
                              (12 << 3) | 7, 0x54, 3});
  const auto parsedHbr = ParseEdidAudioCapabilities(hbr);
  assert(parsedHbr.valid && parsedHbr.reason.empty());
  assert(parsedHbr.codecs[truehd] == AudioCapability::SUPPORTED);
  assert(parsedHbr.codecs[dtshd] == AudioCapability::SUPPORTED);
  assert(!EvaluateAudioPolicy(AudioCodecPolicy::AUTO, parsed.codecs[ac3],
                             NativeAudioSupport::UNAVAILABLE, true, true).enabled);
  for (std::size_t size = 0; size < good.size(); ++size)
    Unknown(ParseEdidAudioCapabilities(std::span(good).first(size)));
  for (std::size_t offset = 0; offset < good.size(); ++offset)
  {
    auto damaged = good;
    damaged[offset] ^= 1;
    Unknown(ParseEdidAudioCapabilities(damaged));
  }
  auto padded = good;
  padded.resize(512, 0xa5);
  assert(ParseEdidAudioCapabilities(padded).descriptors.size() == 3);

  auto basic = Edid({});
  basic[130] = 0;
  basic[131] = 0x40;
  Checksum(std::span(basic).subspan(128));
  parsed = ParseEdidAudioCapabilities(basic);
  assert(parsed.valid && parsed.descriptors.size() == 1);
  assert(parsed.descriptors[0].channels == 2 && parsed.descriptors[0].sampleRates == 7);
  assert(parsed.descriptors[0].detail == 1);
  basic[131] = 0;
  Checksum(std::span(basic).subspan(128));
  parsed = ParseEdidAudioCapabilities(basic);
  assert(parsed.valid && parsed.descriptors.empty());
  for (auto capability : parsed.codecs) assert(capability == AudioCapability::UNSUPPORTED);
  basic.resize(128);
  basic[126] = 0;
  Checksum(basic);
  Unknown(ParseEdidAudioCapabilities(basic));

  for (uint8_t boundary : {1, 2, 3, 128, 255})
  {
    auto damaged = good;
    damaged[130] = boundary;
    Checksum(std::span(damaged).subspan(128));
    Unknown(ParseEdidAudioCapabilities(damaged));
  }
  for (auto data : {Edid({0x21, 0}), Edid({0x20}), Edid({0xe0}),
                    Edid({0, 0, 1}), Edid({0x01, 0}), Edid({0xc1, 0}),
                    Edid({0xe1, 0x11}), Edid({0xe1, 0x12}), Edid({0xe2, 0x78, 4})})
    Unknown(ParseEdidAudioCapabilities(data));
  auto overrun = Edid({0x23, (2 << 3) | 5, 4, 80});
  overrun[130] = 5;
  Checksum(std::span(overrun).subspan(128));
  Unknown(ParseEdidAudioCapabilities(overrun));
  auto badDescriptor = Edid({0x23, (2 << 3) | 5, 0, 80});
  Unknown(ParseEdidAudioCapabilities(badDescriptor));
  auto zeroPadding = Edid({0, 0, 0});
  assert(ParseEdidAudioCapabilities(zeroPadding).valid);
  auto videoAndAudio = Edid({0x41, 16, 0x23, (2 << 3) | 5, 4, 80});
  assert(ParseEdidAudioCapabilities(videoAndAudio).descriptors.size() == 1);
  auto legacy = good;
  legacy[19] = 3;
  Checksum(std::span(legacy).first(128));
  assert(ParseEdidAudioCapabilities(legacy).valid);
  legacy[19] = 2;
  Checksum(std::span(legacy).first(128));
  Unknown(ParseEdidAudioCapabilities(legacy));

  auto multiple = Edid({0x23, (2 << 3) | 5, 4, 80,
                       0x23, (7 << 3) | 5, 4, 192});
  assert(ParseEdidAudioCapabilities(multiple).descriptors.size() == 2);
  multiple.resize(384);
  multiple[126] = 2;
  std::copy(good.begin() + 128, good.end(), multiple.begin() + 256);
  Checksum(std::span(multiple).first(128));
  assert(ParseEdidAudioCapabilities(multiple).descriptors.size() == 5);
  multiple[256] = 0x70;
  Checksum(std::span(multiple).subspan(256));
  Unknown(ParseEdidAudioCapabilities(multiple));

  auto blockMap = good;
  blockMap.resize(384);
  blockMap[126] = 2;
  std::copy(good.begin() + 128, good.end(), blockMap.begin() + 256);
  std::fill(blockMap.begin() + 128, blockMap.begin() + 256, 0);
  blockMap[128] = 0xf0;
  blockMap[129] = 2;
  Checksum(std::span(blockMap).first(128));
  Checksum(std::span(blockMap).subspan(128, 128));
  assert(ParseEdidAudioCapabilities(blockMap).descriptors.size() == 3);
  blockMap[129] = 0x70;
  Checksum(std::span(blockMap).subspan(128, 128));
  Unknown(ParseEdidAudioCapabilities(blockMap));

  for (int field : {18, 19, 20, 126, 129})
  {
    auto damaged = good;
    damaged[field] = field == 19 ? 5 : field == 126 ? 255 : 0;
    Checksum(std::span(damaged).first(128));
    Checksum(std::span(damaged).subspan(128));
    Unknown(ParseEdidAudioCapabilities(damaged));
  }
  std::array<uint8_t, 513> nativeRaw{};
  std::copy(good.begin(), good.end(), nativeRaw.begin() + 1);
  Unknown(ParseEdidAudioCapabilities(nativeRaw));
  std::array<uint8_t, 384> nativeMonitor{};
  nativeMonitor[0] = 0x4c;
  Unknown(ParseEdidAudioCapabilities(nativeMonitor));
}

void Refreshes()
{
  CAudioCapabilityStatePS5 state;
  Unknown(state.Snapshot().detected);
  for (auto policy : state.Snapshot().policies)
    assert(policy == AudioCodecPolicy::AUTO);
  for (auto native : state.Snapshot().native)
    assert(native == NativeAudioSupport::UNAVAILABLE);
  assert(state.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_ON) ==
         AudioCapabilitySettingResult::APPLIED);
  assert(state.SetPolicy(AudioCodec::DTS, AudioCodecPolicy::FORCE_OFF) ==
         AudioCapabilitySettingResult::APPLIED);
  assert(state.SetNativeSupport(AudioCodec::AC3, NativeAudioSupport::FAILED) ==
         AudioCapabilitySettingResult::APPLIED);
  assert(state.SetPolicy(AudioCodec::COUNT, AudioCodecPolicy::AUTO) ==
         AudioCapabilitySettingResult::INVALID_CODEC);
  assert(state.SetNativeSupport(AudioCodec::COUNT, NativeAudioSupport::VERIFIED) ==
         AudioCapabilitySettingResult::INVALID_CODEC);
  assert(state.SetPolicy(AudioCodec::AC3, static_cast<AudioCodecPolicy>(99)) ==
         AudioCapabilitySettingResult::INVALID_POLICY);
  assert(state.SetNativeSupport(AudioCodec::AC3, static_cast<NativeAudioSupport>(99)) ==
         AudioCapabilitySettingResult::INVALID_NATIVE_SUPPORT);

  HdmiAudioCapabilities known;
  known.valid = true;
  known.reason.clear();
  known.codecs.fill(AudioCapability::UNSUPPORTED);
  known.codecs[ac3] = AudioCapability::SUPPORTED;
  auto first = state.BeginRefresh();
  assert(state.CompleteRefresh(first, known) == AudioCapabilityUpdate::APPLIED);
  assert(state.CompleteRefresh(first, {}) == AudioCapabilityUpdate::STALE);
  assert(state.Snapshot().lastSuccessful.has_value());

  first = state.BeginRefresh();
  assert(state.Snapshot().detected.codecs[ac3] == AudioCapability::SUPPORTED);
  auto latest = state.BeginRefresh();
  assert(state.CompleteRefresh(first, {}) == AudioCapabilityUpdate::STALE);
  assert(state.Snapshot().refreshing);
  HdmiAudioCapabilities failed;
  failed.reason = "Native query failed";
  assert(state.CompleteRefresh(latest, failed) == AudioCapabilityUpdate::APPLIED);
  Unknown(state.Snapshot().detected);
  assert(state.Snapshot().lastSuccessful->codecs[ac3] == AudioCapability::SUPPORTED);

  first = state.BeginRefresh();
  state.InvalidateConnection();
  assert(state.CompleteRefresh(first, known) == AudioCapabilityUpdate::STALE);
  Unknown(state.Snapshot().detected);
  auto snapshot = state.Snapshot();
  assert(snapshot.policies[ac3] == AudioCodecPolicy::FORCE_ON);
  assert(snapshot.policies[dts] == AudioCodecPolicy::FORCE_OFF);
  assert(snapshot.native[ac3] == NativeAudioSupport::FAILED);
  latest = state.BeginRefresh();
  assert(state.CompleteRefresh(latest, known) == AudioCapabilityUpdate::APPLIED);
  assert(state.Snapshot().native[ac3] == NativeAudioSupport::FAILED);
  snapshot.detected.codecs[ac3] = AudioCapability::UNKNOWN;
  assert(state.Snapshot().detected.codecs[ac3] == AudioCapability::SUPPORTED);

  const auto policies = state.Snapshot().policies;
  auto invalidPolicies = policies;
  invalidPolicies.back() = static_cast<AudioCodecPolicy>(42);
  assert(state.SetPolicies(invalidPolicies) == AudioCapabilitySettingResult::INVALID_POLICY);
  assert(state.Snapshot().policies == policies);
  assert(state.SetPolicies(policies) == AudioCapabilitySettingResult::APPLIED);

  std::thread observer([&state] {
    for (int i = 0; i < 2000; ++i)
      assert(state.Snapshot().policies[ac3] == AudioCodecPolicy::FORCE_ON);
  });
  for (int i = 0; i < 2000; ++i)
  {
    latest = state.BeginRefresh();
    state.InvalidateConnection();
    assert(state.CompleteRefresh(latest, known) == AudioCapabilityUpdate::STALE);
  }
  observer.join();
}

void AvSettingEdidCapabilities()
{
  auto good = Edid({0x23, (2 << 3) | 5, 4, 80});
  std::array<uint8_t, 513> envelope{};
  std::copy(good.begin(), good.end(), envelope.begin() + 1);
  for (unsigned int count = 0; count <= 255; ++count)
  {
    envelope[0] = static_cast<uint8_t>(count);
    const auto parsed = ParseAvSettingEdidAudioCapabilities(envelope);
    if (count >= 2 && count <= 4)
      assert(parsed.valid && parsed.codecs[ac3] == AudioCapability::SUPPORTED);
    else
      Unknown(parsed);
  }
  envelope[0] = 2;
  for (std::size_t size = 0; size < envelope.size(); ++size)
    Unknown(ParseAvSettingEdidAudioCapabilities(std::span(envelope).first(size)));
  std::vector<uint8_t> oversized(envelope.begin(), envelope.end());
  oversized.push_back(0);
  Unknown(ParseAvSettingEdidAudioCapabilities(oversized));
  // Padding must not masquerade as blocks that the native API did not return.
  envelope[127] = 2;
  Checksum(std::span(envelope).subspan(1, 128));
  Unknown(ParseAvSettingEdidAudioCapabilities(envelope));
  envelope[0] = 3;
  std::copy(good.begin() + 128, good.end(), envelope.begin() + 257);
  assert(ParseAvSettingEdidAudioCapabilities(envelope).valid);
  envelope[0] = 4;
  envelope[127] = 3;
  Checksum(std::span(envelope).subspan(1, 128));
  std::copy(good.begin() + 128, good.end(), envelope.begin() + 385);
  assert(ParseAvSettingEdidAudioCapabilities(envelope).valid);
  envelope[1] = 1;
  Checksum(std::span(envelope).subspan(1, 128));
  assert(ParseAvSettingEdidAudioCapabilities(envelope).valid);
  envelope[1] = 0;
  envelope[127] = 4;
  Checksum(std::span(envelope).subspan(1, 128));
  Unknown(ParseAvSettingEdidAudioCapabilities(envelope));
  envelope[127] = 1;
  Checksum(std::span(envelope).subspan(1, 128));
  envelope[0] = 2;
  const auto expected = ParseEdidAudioCapabilities(good);
  for (unsigned int marker = 0; marker <= 255; ++marker)
  {
    envelope[1] = static_cast<uint8_t>(marker);
    Checksum(std::span(envelope).subspan(1, 128));
    const auto unchanged = envelope;
    const auto parsed = ParseAvSettingEdidAudioCapabilities(envelope);
    assert(envelope == unchanged);
    if (marker <= 1)
    {
      assert(parsed.valid && parsed.codecs == expected.codecs);
      assert(parsed.descriptors == expected.descriptors);
      if (marker == 1)
        Unknown(ParseEdidAudioCapabilities(std::span(envelope).subspan(1, good.size())));
      for (std::size_t offset = 1; offset <= good.size(); ++offset)
      {
        auto corrupted = envelope;
        corrupted[offset] ^= 1;
        Unknown(ParseAvSettingEdidAudioCapabilities(corrupted));
      }
    }
    else
      Unknown(parsed);
  }
  std::copy(good.begin(), good.end(), envelope.begin() + 1);
  envelope[1] = 1;
  Unknown(ParseAvSettingEdidAudioCapabilities(envelope));
  envelope[1] = 0;
  std::fill(envelope.begin() + 257, envelope.end(), 0xa5);
  assert(ParseAvSettingEdidAudioCapabilities(envelope).valid);
  std::array<uint8_t, 384> nativeMonitor{};
  Unknown(ParseAvSettingEdidAudioCapabilities(nativeMonitor));
  Unknown(ParseAvSettingEdidAudioCapabilities(good));
}

void NativeMonitorCapabilities()
{
  const std::array<std::array<uint8_t, 8>, 6> tv{{
      {1, 2, 7, 0, 0x1f, 0, 0, 0},
      {2, 6, 0x50, 0, 7, 0, 0, 0},
      {7, 6, 0xc0, 0, 7, 0, 0, 0},
      {10, 8, 1, 0, 6, 0, 0, 0},
      {11, 6, 1, 0, 0x1f, 0, 0, 0},
      {12, 8, 3, 0, 4, 0, 0, 0}}};
  auto parsed = ParseNativeAudioMonitorCapabilities(tv);
  assert(parsed.valid && parsed.descriptors.size() == tv.size());
  assert(parsed.codecs[ac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[eac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[dts] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[truehd] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[dtshd] == AudioCapability::SUPPORTED);
  assert(parsed.descriptors[0].channels == 2 && parsed.descriptors[0].sampleRates == 0x1f);
  assert(parsed.descriptors[2].detail == 0xc0);
  const std::array<std::array<uint8_t, 8>, 7> receiver{{
      {1, 8, 7, 0, 0x7f, 0, 0, 0},
      {12, 8, 3, 0, 0x54, 0, 0, 0},
      {10, 8, 3, 0, 4, 0, 0, 0},
      {2, 6, 0x50, 0, 7, 0, 0, 0},
      {7, 6, 0xc0, 0, 7, 0, 0, 0},
      {11, 8, 3, 0, 0x7e, 0, 0, 0},
      {11, 8, 1, 0, 0x7e, 0, 0, 0}}};
  parsed = ParseNativeAudioMonitorCapabilities(receiver);
  assert(parsed.valid && parsed.descriptors.size() == receiver.size());
  assert(parsed.descriptors[0].channels == 8 && parsed.descriptors[0].sampleRates == 0x7f);
  assert(parsed.codecs[ac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[eac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[dts] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[truehd] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[dtshd] == AudioCapability::SUPPORTED);
  Unknown(ParseNativeAudioMonitorCapabilities({}));
  std::array<std::array<uint8_t, 8>, 17> maximum;
  maximum.fill(tv[1]);
  Unknown(ParseNativeAudioMonitorCapabilities(maximum));
  parsed = ParseNativeAudioMonitorCapabilities(std::span(maximum).first(16));
  assert(parsed.valid && !parsed.reason.empty());
  assert(parsed.codecs[ac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[dts] == AudioCapability::UNKNOWN);
  parsed = ParseNativeAudioMonitorCapabilities(std::span(maximum).first(1));
  assert(parsed.valid && parsed.codecs[dts] == AudioCapability::UNSUPPORTED);
  for (const auto& [field, value] : std::array<std::pair<std::size_t, uint8_t>, 13>{{
      {0, 0}, {0, 16}, {1, 0}, {1, 9}, {3, 1}, {4, 0}, {4, 0x80},
      {5, 1}, {6, 1}, {7, 1}, {2, 0}, {2, 8}, {2, 0x80}}})
  {
    auto invalid = tv;
    invalid[0][field] = value;
    Unknown(ParseNativeAudioMonitorCapabilities(invalid));
  }
  auto extended = tv;
  extended[5] = {15, 8, 1, 0, 4, 0, 0, 0};
  parsed = ParseNativeAudioMonitorCapabilities(extended);
  assert(parsed.valid && parsed.codecs[ac3] == AudioCapability::SUPPORTED);
  assert(parsed.codecs[truehd] == AudioCapability::UNKNOWN);
}

int main()
{
  Descriptors();
  EdidCapabilities();
  AvSettingEdidCapabilities();
  NativeMonitorCapabilities();
  Policies();
  Refreshes();
}
"""


class AudioCapabilityTests(unittest.TestCase):
    def test_capabilities_and_policy(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            source = path / "audio-capabilities.cpp"
            source.write_text(HARNESS)
            output = path / "audio-capabilities"
            subprocess.run(
                [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-g", "-pthread",
                 "-I" + str(ROOT / "xbmc"), str(source),
                 str(ROOT / "xbmc/platform/ps5/audio/AudioCapabilitiesPS5.cpp"),
                 "-o", str(output)],
                check=True,
            )
            subprocess.run([str(output)], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
