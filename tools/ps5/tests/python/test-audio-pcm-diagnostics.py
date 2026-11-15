#!/usr/bin/env python3
"""Check bounded PCM channel statistics without retaining or modifying audio."""
# SPDX-License-Identifier: GPL-2.0-or-later

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import ps5_test_paths

ROOT = ps5_test_paths.ROOT

LOG = r"""
#pragma once
#include <array>
#include <cstdint>
#include <string>
#include <vector>
enum { LOGINFO, LOGWARNING };
struct Report
{
  unsigned int rate, frames;
  uint64_t start;
  std::string rms, peak, invalid;
};
inline std::vector<Report> reports;
inline unsigned int warnings = 0;
struct CLog
{
  static void Log(int, const char*, const char*, const std::string&, unsigned int rate,
                  uint64_t start, unsigned int frames, const std::string&,
                  const std::string& rms, const std::string& peak, const std::string& invalid)
  {
    reports.push_back({rate, frames, start, rms, peak, invalid});
  }
  static void Log(int, const char*, const char*, unsigned int, unsigned int) { ++warnings; }
};
"""

HARNESS = r"""
#include "platform/ps5/audio/PcmChannelDiagnosticsPS5.h"
#include <cassert>
#include <limits>
#include <vector>
using KODI::PLATFORM::PS5::CPcmChannelDiagnosticsPS5;

template<typename T> void Check(T positive, T zero)
{
  reports.clear();
  CPcmChannelDiagnosticsPS5 meter("test");
  meter.Configure(4, 2, "FL,FR", "source");
  const std::vector<T> input{positive, zero, positive, zero, positive, zero, positive, zero};
  const auto original = input;
  const auto* data = reinterpret_cast<const uint8_t*>(input.data());
  meter.Add<T>(&data, 3, false);
  assert(reports.empty());
  data += 6 * sizeof(T);
  meter.Add<T>(&data, 1, false);
  assert(input == original && reports.size() == 1);
  assert(reports[0].start == 0 && reports[0].frames == 4);
  assert(reports[0].rms == "2.500000e-01,0.000000e+00");
  assert(reports[0].peak == reports[0].rms && reports[0].invalid == "0,0");

  const std::array<T, 2> left{zero, zero}, right{positive, positive};
  const uint8_t* planes[]{reinterpret_cast<const uint8_t*>(left.data()),
                           reinterpret_cast<const uint8_t*>(right.data())};
  meter.Add<T>(planes, 2, true);
  meter.Configure(4, 2, "FL,FR", "source"); // Same format must not reset a partial window.
  meter.Finish();
  assert(reports.size() == 2 && reports[1].start == 4 && reports[1].frames == 2);
  assert(reports[1].rms == "0.000000e+00,2.500000e-01");
  meter.Finish();
  assert(reports.size() == 2);
}

int main()
{
  Check<float>(0.25f, 0.0f);
  Check<double>(0.25, 0.0);
  Check<int16_t>(8192, 0);
  Check<int32_t>(536870912, 0);
  Check<int64_t>(INT64_C(2305843009213693952), 0);
  Check<uint8_t>(160, 128);

  reports.clear();
  CPcmChannelDiagnosticsPS5 meter("test");
  meter.Configure(2, 2, "FL,FR", "invalid");
  const std::array<float, 4> nonfinite{std::numeric_limits<float>::quiet_NaN(), 0.5f,
                                      std::numeric_limits<float>::infinity(), -0.5f};
  const auto* data = reinterpret_cast<const uint8_t*>(nonfinite.data());
  meter.Add<float>(&data, 2, false);
  assert(reports.size() == 1 && reports[0].invalid == "2,0");
  assert(reports[0].rms == "0.000000e+00,5.000000e-01");

  reports.clear();
  meter.Configure(4, 8, "FL,FR,FC,LFE,BL,BR,SL,SR", "eight");
  for (unsigned int active = 0; active < 8; ++active)
  {
    std::array<float, 32> samples{};
    for (unsigned int frame = 0; frame < 4; ++frame)
      samples[frame * 8 + active] = 0.25f;
    const auto* block = reinterpret_cast<const uint8_t*>(samples.data());
    meter.Add<float>(&block, 4, false);
    std::string expected;
    for (unsigned int channel = 0; channel < 8; ++channel)
      expected += (channel ? "," : "") +
                  std::string(channel == active ? "2.500000e-01" : "0.000000e+00");
    assert(reports.back().rms == expected);
  }
  assert(reports.size() == 8); // One report per audio second, not one per packet/channel.
  meter.Configure(0, 0, "", "unsupported");
  meter.Add<float>(&data, 2, false);
  assert(warnings == 1 && reports.size() == 8);
  meter.Configure(48000, 9, "unsupported", "source");
  meter.Configure(48000, 9, "unsupported", "source");
  meter.Add<float>(&data, 2, false);
  assert(warnings == 2 && reports.size() == 8);
}
"""


class PcmDiagnosticsTests(unittest.TestCase):
    def test_packed_planar_formats_and_window_boundaries(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        with tempfile.TemporaryDirectory(prefix="ps5-pcm-diagnostics-") as temporary:
            path = Path(temporary)
            (path / "utils").mkdir()
            (path / "utils/log.h").write_text(LOG)
            (path / "diagnostics.cpp").write_text(HARNESS)
            output = path / "diagnostics"
            subprocess.run(
                [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-g", "-I" + str(path),
                 "-I" + str(ROOT / "xbmc"), str(path / "diagnostics.cpp"),
                 "-o", str(output)], check=True)
            subprocess.run([str(output)], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
