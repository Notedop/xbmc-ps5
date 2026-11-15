#!/usr/bin/env python3
"""Actual-source native stream queue/lifecycle tests; no console or native imports."""
# SPDX-License-Identifier: GPL-2.0-or-later

import importlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import ps5_test_paths

ROOT = ps5_test_paths.ROOT
LOG = importlib.import_module("test-audio-monitor").LOG

HARNESS = r"""
#include "platform/ps5/audio/AudioNativeStreamPS5.h"
#include "platform/ps5/audio/AudioMonitorPS5.h"
#include "platform/ps5/sce/SceAudioOut.h"
#include <algorithm>
#include <atomic>
#include <cassert>
#include <condition_variable>
#include <cstring>
#include <deque>
#include <mutex>
#include <string>
#include <vector>
using namespace KODI::PLATFORM::PS5;
using namespace std::chrono_literals;
std::string scenario;
uint32_t mode;
std::size_t grainBytes;
std::vector<std::string> calls;
std::vector<uint8_t> submitted, consumed;
std::deque<std::vector<uint8_t>> queue;
std::atomic<int> fatal{0};
std::mutex mutex;
std::condition_variable deadline;
int owned = 0, outputs = 0;
void Phase(const std::string& phase)
{
  calls.push_back(phase);
  if (scenario == "timeout-" + phase)
  {
    std::unique_lock lock(mutex);
    assert(deadline.wait_for(lock, 2s, [] { return fatal.load() != 0; }));
  }
}
void Fatal()
{
  {
    std::lock_guard lock(mutex);
    ++fatal;
  }
  deadline.notify_one();
}
int32_t KODI::PLATFORM::PS5::InitializeAudioOutPS5()
{
  Phase("init");
  return scenario == "init-failure" ? -1 : 0;
}
extern "C" int32_t sceAudioOutSysOpen(int32_t user, uint32_t requestedMode)
{
  Phase("open");
  assert(user == 0xff && requestedMode == mode && owned++ == 0);
  return scenario == "open-failure" ? -1 : 42;
}
extern "C" int32_t sceAudioOutSysConfigureOutput(int32_t selector, uint32_t flags,
                                                uint32_t requestedMode, uint8_t policy, void* aux)
{
  const bool reset = requestedMode == 0xff;
  Phase(reset ? "reset" : "configure");
  assert(owned == 1 && selector == 1 && flags == 0 && policy == 0xff && !aux);
  assert(reset || requestedMode == mode);
  return scenario == (reset ? "reset-failure" : "configure-failure") ? -1 : 0;
}
extern "C" int32_t sceAudioOutSysClose(int32_t handle)
{
  Phase("close");
  assert(handle == 42 && owned == 1);
  if (scenario == "close-failure") return -1;
  --owned;
  queue.clear();
  return 0;
}
extern "C" int32_t sceAudioOutOutput(int32_t handle, const void* data)
{
  assert(handle == 42 && owned == 1);
  Phase(data ? "output" : "drain");
  if (scenario == (data ? "output-failure" : "drain-failure")) return -1;
  // The actual null-buffer contract only makes one slot available.
  if (queue.size() == 3)
  {
    consumed.insert(consumed.end(), queue.front().begin(), queue.front().end());
    queue.pop_front();
  }
  if (data)
  {
    assert(reinterpret_cast<uintptr_t>(data) % 64 == 0);
    const auto* bytes = static_cast<const uint8_t*>(data);
    queue.emplace_back(bytes, bytes + grainBytes);
    submitted.insert(submitted.end(), bytes, bytes + grainBytes);
    ++outputs;
  }
  return data ? 1024 : 0x100;
}
int main(int argc, char** argv)
{
  assert(argc == 3);
  scenario = argv[1];
  mode = std::stoul(argv[2]);
  const auto format = GetNativeAudioStreamFormatPS5(mode);
  assert(format);
  assert(format->qualified);
  grainBytes = format->GrainBytes();
  assert(grainBytes <= 32768);
  assert(!GetNativeAudioStreamFormatPS5(1) && !GetNativeAudioStreamFormatPS5(8));
  assert(!GetNativeAudioStreamFormatPS5(0xffffffff));
  CNativeAudioStreamPS5 stream(Fatal, scenario.starts_with("timeout-") ? 10ms : 2s);
  if (scenario == "invalid")
  {
    assert(!stream.Open(1) && !stream.Write({}) && !stream.Flush());
    assert(stream.Drain() && stream.Close() && stream.GetDelay() == 0);
    CNativeAudioStreamPS5 noHook({});
    assert(!noHook.Open(mode));
    CNativeAudioStreamPS5 noBudget(Fatal, 0ms);
    assert(!noBudget.Open(mode));
    assert(calls.empty() && !fatal);
    return 0;
  }
  bool ok = stream.Open(mode);
  std::vector<uint8_t> source(61440 * 3);
  for (std::size_t i = 0; i < source.size(); ++i)
    source[i] = static_cast<uint8_t>(i % 251 + 1);
  if (ok && scenario == "ownership")
  {
    CNativeAudioStreamPS5 second(Fatal);
    const auto before = calls.size();
    assert(!second.Open(mode) && calls.size() == before);
    assert(stream.Close() && second.Open(mode) && second.Close() && !fatal);
    return 0;
  }
  if (ok && scenario == "unaligned")
  {
    assert(!stream.Write(std::span(source).first(format->FrameBytes() - 1)));
    assert(submitted.empty() && stream.GetDelay() == 0 && !fatal);
    assert(stream.Close());
    return 0;
  }
  if (ok)
  {
    const auto bytes = std::span(source);
    // Deliberately split MAT-size packets both within and across native grains.
    const auto first = format->FrameBytes() * 7;
    ok = stream.Write(bytes.first(first));
    if (ok)
    {
      assert(submitted.empty() && stream.GetDelay() > 0);
      assert(stream.GetDelay() < stream.GetCacheTotal());
      ok = stream.Write(bytes.subspan(first, 61440 - first)) &&
           stream.Write(bytes.subspan(61440, 61440)) &&
           stream.Write(bytes.subspan(122880));
    }
  }
  if (ok && scenario == "flush")
  {
    const auto count = submitted.size();
    assert(stream.Write(std::span(source).first(format->FrameBytes())));
    assert(stream.Flush() && submitted.size() == count && stream.GetDelay() == 0);
    assert(calls[calls.size()-5] == "reset" && calls[calls.size()-4] == "close");
    const std::vector<uint8_t> replacement(grainBytes, 0xab);
    assert(stream.Write(replacement) && stream.Drain() && stream.Close());
    assert(std::equal(replacement.begin(), replacement.end(), submitted.begin() + count));
    assert(!fatal);
    return 0;
  }
  if (ok) ok = stream.Drain();
  if (ok)
  {
    assert(stream.GetDelay() == 0);
    assert(consumed.size() >= source.size());
    assert(std::equal(source.begin(), source.end(), consumed.begin()));
    assert(std::equal(source.begin(), source.end(), submitted.begin()));
    assert(std::all_of(submitted.begin() + source.size(), submitted.end(),
                       [](uint8_t b) { return b == 0; }));
    const auto count = outputs;
    assert(stream.Drain() && outputs == count); // no extra silence on a second drain
    ok = stream.Close();
  }
  if (scenario.ends_with("-failure") || scenario.starts_with("timeout-"))
  {
    assert(!ok && fatal == 1);
    const auto count = calls.size();
    assert(!stream.Write(source) && !stream.Flush() && !stream.Drain() && !stream.Close());
    assert(calls.size() == count); // never retry/reset behind an uncertain call
    if (scenario.starts_with("timeout-"))
      assert(calls.back() == scenario.substr(8));
  }
  else assert(ok && !fatal && owned == 0);
}
"""


class AudioStreamTests(unittest.TestCase):
    def test_streaming_modes_queue_tail_and_owned_lifecycle(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        with tempfile.TemporaryDirectory(prefix="ps5-audio-stream-") as temporary:
            path = Path(temporary)
            (path / "utils").mkdir()
            (path / "utils/log.h").write_text(LOG)
            (path / "stream.cpp").write_text(HARNESS)
            output = path / "stream"
            subprocess.run(
                [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror", "-pthread",
                 "-fsanitize=address,undefined", "-g", "-I" + str(path),
                 "-I" + str(ROOT / "xbmc"), str(path / "stream.cpp"),
                 str(ROOT / "xbmc/platform/ps5/audio/AudioNativeStreamPS5.cpp"),
                 "-o", str(output)], check=True)
            for mode in (0, 2, 3, 5, 6, 7, 19, 20, 21, 22, 23, 24, 52, 56):
                for scenario in (
                    "success", "flush", "ownership", "unaligned", "invalid",
                    *(f"{phase}-failure" for phase in (
                        "init", "open", "configure", "output", "drain", "reset", "close")),
                    *(f"timeout-{phase}" for phase in (
                        "init", "open", "configure", "output", "drain", "reset", "close")),
                ):
                    with self.subTest(mode=mode, scenario=scenario):
                        subprocess.run([str(output), scenario, str(mode)], check=True, timeout=5)


if __name__ == "__main__":
    unittest.main()
