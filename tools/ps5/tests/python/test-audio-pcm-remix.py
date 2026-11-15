#!/usr/bin/env python3
"""Numerically test the production PCM resampler (host FFmpeg development libraries required)."""
# SPDX-License-Identifier: GPL-2.0-or-later

import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import ps5_test_paths

ROOT = ps5_test_paths.ROOT

HARNESS = r"""
#include "cores/AudioEngine/Engines/ActiveAE/ActiveAEResampleFFMPEG.h"
#include "cores/AudioEngine/Utils/AEAudioFormat.h"
#include "utils/log.h"
extern "C" {
#include <libavutil/channel_layout.h>
}
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cmath>
#include <string>
#include <vector>
using namespace ActiveAE;
using namespace std::chrono_literals;

enum { MODE_PCM, MODE_RAW, MODE_TRANSCODE, AE_DEVTYPE_IEC958 };
struct AudioSettings
{
  int channels{AE_CH_LAYOUT_7_1}, config{AE_CONFIG_AUTO};
  unsigned int samplerate{48000};
  bool passthrough{false}, ac3passthrough{false}, ac3transcode{false};
  bool stereoupmix{false}, eac3passthrough{false};
  std::string device{"PS5:main"}, passthroughdevice{"PS5:native"};
};
struct CActiveAE
{
  AudioSettings m_settings;
  AEAudioFormat m_internalFormat;
  int m_mode{MODE_PCM};
  std::vector<int> m_streams{1};
  std::chrono::milliseconds m_extKeepConfig{1000};
  struct {
    bool SupportsFormat(const std::string&, const AEAudioFormat&) { return true; }
    int GetDeviceType(const std::string&) { return -1; }
  } m_sink;
  struct { int GetWaterLevel() { return 1; } } m_stats;
  void ApplySettingsToFormat(AEAudioFormat&, const AudioSettings&, int*);
  bool SelectTranscodeFormatPS5(const AudioSettings&, AEAudioFormat&) { return false; }
};
APPLY_SETTINGS

SampleConfig Config(uint64_t layout, int channels)
{
  return {AV_SAMPLE_FMT_FLT, layout, channels, 48000, 32, 0};
}

int main()
{
  CActiveAE engine;
  engine.m_internalFormat.m_channelLayout = AE_CH_LAYOUT_7_1;
  for (const unsigned int channels : {8u, 2u, 8u, 6u, 2u})
  {
    engine.m_settings.channels = channels == 2 ? AE_CH_LAYOUT_2_0 :
                                channels == 6 ? AE_CH_LAYOUT_5_1 : AE_CH_LAYOUT_7_1;
    for (const int config : {AE_CONFIG_AUTO, AE_CONFIG_FIXED, AE_CONFIG_MATCH})
    for (bool raw : {false, true})
    {
      engine.m_settings.config = config;
      AEAudioFormat request;
      request.m_dataFormat = raw ? AE_FMT_RAW : AE_FMT_FLOAT;
      request.m_channelLayout = AE_CH_LAYOUT_7_1;
      int mode = -1;
      engine.ApplySettingsToFormat(request, engine.m_settings, &mode);
      assert(mode == (raw ? MODE_RAW : MODE_PCM));
#ifdef TARGET_PS5
      assert(request.m_channelLayout.Count() == (raw ? 8 : channels));
#else
      assert(request.m_channelLayout.Count() ==
             (raw || config == AE_CONFIG_AUTO ? 8 : channels));
#endif
    }
  }
  for (const auto layout : {AV_CH_LAYOUT_5POINT1, AV_CH_LAYOUT_5POINT1_BACK,
                            AV_CH_LAYOUT_7POINT1})
  {
    const unsigned int channels = layout == AV_CH_LAYOUT_7POINT1 ? 8 : 6;
    for (unsigned int active = 0; active < channels; ++active)
    {
      std::vector<float> input(1024 * channels);
      for (unsigned int frame = 0; frame < 1024; ++frame)
        input[frame * channels + active] = 0.25f;
      uint8_t* src = reinterpret_cast<uint8_t*>(input.data());

      // TV/ARC: downmix in Kodi, before handing stereo to the system mixer.
      for (float sub : {0.0f, SUB_LEVEL})
      {
        CActiveAEResampleFFMPEG mixer;
        assert(mixer.Init(Config(AV_CH_LAYOUT_STEREO, 2), Config(layout, channels),
                          false, true, std::sqrt(0.5), nullptr, AE_QUALITY_MID, false, sub));
        std::vector<float> stereo(1024 * 2);
        uint8_t* dst = reinterpret_cast<uint8_t*>(stereo.data());
        assert(mixer.Resample(&dst, 1024, &src, 1024, 1.0) == 1024);
        for (unsigned int frame = 0; frame < 1024; ++frame)
        {
          const float left = stereo[frame * 2], right = stereo[frame * 2 + 1];
          assert(std::isfinite(left) && std::isfinite(right));
          assert(std::abs(left) <= 1.0f && std::abs(right) <= 1.0f);
          if (active == 3 && sub == 0.0f)
            assert(left == 0.0f && right == 0.0f); // Reproduce the old missing LFE.
          else if (active == 2 || active == 3)
            assert(left > 0.0f && right > 0.0f);
          else if (active % 2 == 0)
            assert(left > 0.0f && right == 0.0f);
          else
            assert(left == 0.0f && right > 0.0f);
        }
      }

      // Direct multichannel: the sink remapper must neither drop nor duplicate a speaker.
      CActiveAEResampleFFMPEG remapper;
      CAEChannelInfo port(AE_CH_LAYOUT_7_1);
      assert(remapper.Init(Config(AV_CH_LAYOUT_7POINT1, 8), Config(layout, channels),
                           false, true, std::sqrt(0.5), &port, AE_QUALITY_MID, false, SUB_LEVEL));
      std::vector<float> output(1024 * 8);
      uint8_t* dst = reinterpret_cast<uint8_t*>(output.data());
      assert(remapper.Resample(&dst, 1024, &src, 1024, 1.0) == 1024);
      const auto target = layout == AV_CH_LAYOUT_5POINT1 && active >= 4 ? active + 2 : active;
      for (unsigned int frame = 0; frame < 1024; ++frame)
        for (unsigned int channel = 0; channel < 8; ++channel)
          assert(output[frame * 8 + channel] == (channel == target ? 0.25f : 0.0f));
    }
  }
}
"""

UTIL = r"""
#pragma once
#include "cores/AudioEngine/Utils/AEChannelInfo.h"
#include <cstdint>
#include <cstring>
extern "C" {
#include <libavutil/channel_layout.h>
}
struct CAEUtil
{
  static AVChannel GetAVChannel(AEChannel channel);
  static int GetAVChannelIndex(AEChannel channel, uint64_t mask);
};
"""


class PcmRemixTests(unittest.TestCase):
    def test_all_channels_reach_stereo_and_multichannel_outputs(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        flags = subprocess.run(
            ["pkg-config", "--cflags", "--libs", "libswresample", "libavutil"],
            text=True, capture_output=True, check=True).stdout
        settings = ET.parse(ROOT / "system/settings/ps5.xml")
        level = int(settings.find(".//setting[@id='audiooutput.mixsublevel']/default").text)
        self.assertEqual(level, 50)
        utility = (ROOT / "xbmc/cores/AudioEngine/Utils/AEUtil.cpp").read_text()
        mapping = re.findall(
            r"(?:enum AVChannel|int) CAEUtil::(?:GetAVChannel|GetAVChannelIndex)\(.*?\n\}",
            utility, re.S)
        self.assertEqual(len(mapping), 2)
        interface = (ROOT / "xbmc/cores/AudioEngine/Interfaces/AE.h").read_text()
        types = re.findall(r"(?:enum AEQuality|struct SampleConfig)\n\{.*?\n\};",
                           interface, re.S)
        self.assertEqual(len(types), 2)
        macros = re.findall(r"^#define AE_CONFIG_.*", interface, re.M)
        active = (ROOT / "xbmc/cores/AudioEngine/Engines/ActiveAE/ActiveAE.cpp").read_text()
        apply = re.search(r"void CActiveAE::ApplySettingsToFormat\(.*?\n\}", active, re.S)
        self.assertIsNotNone(apply)
        with tempfile.TemporaryDirectory(prefix="ps5-pcm-remix-") as temporary:
            path = Path(temporary)
            fixtures = {
                "cores/AudioEngine/Utils/AEUtil.h": UTIL,
                "cores/AudioEngine/Interfaces/AE.h": """#pragma once
#include <cstdint>
extern "C" {
#include <libavutil/samplefmt.h>
}
""" + "\n".join([*macros, *types]),
                "utils/log.h": """#pragma once
enum { LOGERROR, LOGINFO };
struct CLog { template<class... T> static void Log(int, const char*, T&&...) {} };
""",
                "remix.cpp": HARNESS.replace("SUB_LEVEL", f"{level / 100}f").replace(
                    "APPLY_SETTINGS", apply.group()),
                "mapping.cpp": '#include "cores/AudioEngine/Utils/AEUtil.h"\n' + "\n".join(mapping),
            }
            for name, text in fixtures.items():
                target = path / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            for platform in ("ps5", "other"):
                output = path / platform
                subprocess.run(
                    [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                     "-Wno-unused-parameter", "-fsanitize=address,undefined", "-g",
                     *(["-DTARGET_PS5"] if platform == "ps5" else []),
                     "-I" + str(path), "-I" + str(ROOT / "xbmc"),
                     str(path / "remix.cpp"),
                     str(path / "mapping.cpp"),
                     str(ROOT / "xbmc/cores/AudioEngine/Engines/ActiveAE/ActiveAEResampleFFMPEG.cpp"),
                     str(ROOT / "xbmc/cores/AudioEngine/Utils/AEChannelInfo.cpp"),
                     *shlex.split(flags), "-o", str(output)], check=True)
                subprocess.run([str(output)], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
