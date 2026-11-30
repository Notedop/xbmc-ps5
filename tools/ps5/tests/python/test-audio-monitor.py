#!/usr/bin/env python3
"""Exercise the native HDMI query and the owned capability service."""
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
#include <atomic>
#include <cstring>
enum { LOGDEBUG, LOGINFO, LOGWARNING, LOGERROR };
inline std::atomic<unsigned int> errors{0}, records{0}, completed{0}, joining{0};
struct CLog
{
  template<class... Args> static void Log(int level, const char* text, Args&&...)
  {
    if (level == LOGERROR) ++errors;
    if (std::strstr(text, "record {}:")) ++records;
    if (std::strstr(text, "DONE;")) ++completed;
    if (std::strstr(text, "joining worker")) ++joining;
  }
};
"""

HARNESS = r"""
#include "platform/ps5/audio/AudioCapabilityServicePS5.h"
#include "platform/ps5/audio/AudioEdidPS5.h"
#include "platform/ps5/audio/AudioMonitorPS5.h"
#include "utils/log.h"
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <memory>
#include <string>
#include <thread>
using namespace KODI::PLATFORM::PS5;

std::string scenario;
std::atomic<unsigned int> initializations{0}, queries{0};
std::atomic<unsigned int> counterQueries{0}, connectionCounter{1};
std::atomic<bool> counterFailure{false};
std::mutex queryMutex;
std::condition_variable queryEvent;
bool queryEntered = false, releaseQuery = false;

std::optional<HdmiConnectionCounters> KODI::PLATFORM::PS5::QueryHdmiConnectionCountersPS5()
{
  const auto call = ++counterQueries;
  if (((scenario == "watcher-shutdown" || scenario == "watcher-edid-shutdown") && call == 3) ||
      (scenario == "watcher-transient-failure" && call == 4))
  {
    std::unique_lock lock(queryMutex);
    queryEntered = true;
    queryEvent.notify_all();
    queryEvent.wait(lock, [] { return releaseQuery; });
  }
  if (counterFailure || (scenario == "watcher-retry" && call == 1) ||
      ((scenario == "watcher-counter-refresh-failure" ||
        scenario == "watcher-counter-change-failure") && call == 3))
    return std::nullopt;
  return HdmiConnectionCounters{connectionCounter.load(), 2};
}

HdmiAudioCapabilities KODI::PLATFORM::PS5::QueryAudioEdidPS5()
{
  HdmiAudioCapabilities capabilities;
  if (scenario == "edid-success" || scenario == "monitor-capabilities-edid" ||
      (scenario == "monitor-capabilities-retry" && queries > 1) ||
      scenario.starts_with("watcher-") ||
      scenario.starts_with("notification-") ||
      (scenario == "edid-failed-refresh" && queries == 1))
  {
    capabilities.valid = true;
    capabilities.reason.clear();
    capabilities.codecs.fill(AudioCapability::UNSUPPORTED);
    capabilities.codecs[0] = AudioCapability::SUPPORTED;
  }
  if (scenario == "watcher-race" && queries == 1)
    ++connectionCounter;
  if (scenario == "watcher-counter-change-failure" && queries == 2)
    ++connectionCounter;
  if (scenario == "monitor-capabilities-retry" && capabilities.valid)
    capabilities.descriptors = {{1, 8, 4, 7}};
  if ((scenario == "watcher-counter-refresh-failure" ||
       scenario == "watcher-counter-change-failure") && queries > 1)
    capabilities.descriptors = {{1, 8, 4, 7}};
  if (scenario == "watcher-pcm-change")
    capabilities.descriptors = {{1, static_cast<uint8_t>(connectionCounter == 2 ? 8 : 2), 4, 7}};
  if ((scenario == "watcher-edid-retry" && queries == 1) ||
      (scenario == "watcher-edid-backoff" && queries <= 3) ||
      (scenario == "watcher-edid-connection" && queries == 2) ||
      (scenario == "notification-retry" && queries == 3) ||
      (scenario == "watcher-edid-stale" && queries <= 2) ||
      (scenario == "watcher-edid-shutdown" && queries == 1))
  {
    capabilities.valid = false;
    capabilities.reason = "Invalid EDID header";
  }
  if (scenario.starts_with("monitor-capabilities") && !capabilities.valid)
    capabilities.reason = "Invalid EDID header";
  if (scenario == "monitor-capabilities-race" && queries == 1)
    ++connectionCounter;
  return capabilities;
}

extern "C" int32_t sceAudioOutInit()
{
  const unsigned int attempt = ++initializations;
  if (scenario == "init-failure" || (scenario == "retry" && attempt == 1))
    return -1;
  std::this_thread::sleep_for(std::chrono::milliseconds(1));
  return 0;
}

#ifndef TEST_UNBOUND_MONITOR
extern "C" int32_t sceAudioOutSysGetHdmiMonitorInfo(int32_t selector, void* info, uint32_t size)
{
  const unsigned int call = ++queries;
  assert(selector == 1 && size == 0x180);
  assert(reinterpret_cast<uintptr_t>(info) % 64 == 0);
  auto* bytes = static_cast<uint8_t*>(info);
  for (unsigned int i = 0; i < size; ++i)
    assert(bytes[i] == 0);
  if (((scenario == "lifetime" || scenario == "destruction" ||
       scenario == "concurrent-stop" || scenario == "coalescing" ||
       scenario == "connection") && call == 1) ||
      ((scenario == "watcher-change" || scenario == "watcher-change-stop" ||
        scenario == "watcher-edid-stale") && call == 2) ||
      ((scenario == "notification-basic" || scenario == "notification-retry") && call == 3))
  {
    std::unique_lock lock(queryMutex);
    queryEntered = true;
    queryEvent.notify_all();
    queryEvent.wait(lock, [] { return releaseQuery; });
  }
  if (scenario == "before-guard") bytes[-1] = 0;
  if (scenario == "after-guard") bytes[size] = 0;
  const unsigned int count = scenario == "empty" ? 0 :
                             scenario == "maximum" ? 16 :
                             scenario == "over-capacity" ? 17 : 1;
  bytes[0x94] = count;
  // Conversion consumes only the lower 16 count bits; do not invent padding semantics.
  bytes[0x96] = 0x7a;
  for (unsigned int i = 0; i < std::min(count, 16u); ++i)
  {
    const unsigned int offset = 0x98 + i * 8;
    for (unsigned int field = 0; field < 8; ++field)
      bytes[offset + field] = field + 1;
    if (scenario == "coalescing" || scenario == "connection")
      bytes[offset] = call;
  }
  if (scenario.starts_with("monitor-capabilities"))
  {
    bytes[0x94] = scenario == "monitor-capabilities-empty" ? 0 : 3;
    const std::array<uint8_t, 24> descriptors{
        1, 2, 7, 0, 7, 0, 0, 0,
        2, 6, 80, 0, 7, 0, 0, 0,
        10, 8, 1, 0, 4, 0, 0, 0};
    std::copy(descriptors.begin(), descriptors.end(), bytes + 0x98);
    if (scenario == "monitor-capabilities-invalid")
      bytes[0x99] = 0;
    if (scenario == "monitor-capabilities-loss" && call > 1)
      return -1;
    if (scenario == "monitor-capabilities-pcm-change" && call > 1)
    {
      bytes[0x99] = 8;
      bytes[0x9a] = 4;
      bytes[0x9c] = 0x54;
    }
  }
  return scenario == "query-failure" ? -1 :
         scenario == "failed-refresh" && call == 2 ? -1 :
         scenario == "positive-result" ? 1 : 0;
}
#endif

template<class Predicate> void Wait(
    Predicate predicate, std::chrono::seconds timeout = std::chrono::seconds(6))
{
  const auto deadline = std::chrono::steady_clock::now() + timeout;
  while (!predicate())
  {
    assert(std::chrono::steady_clock::now() < deadline);
    std::this_thread::yield();
  }
}

int main(int argc, char** argv)
{
  assert(argc == 2);
  scenario = argv[1];
  if (scenario.starts_with("monitor-capabilities"))
  {
    std::atomic<unsigned int> notifications{0};
    CAudioCapabilityServicePS5 service([&] { ++notifications; });
    assert(service.Start());
    Wait([&] { return !service.Snapshot().capabilities.refreshing; });
    if (scenario == "monitor-capabilities-race")
    {
      assert(!service.Snapshot().capabilities.detected.valid);
      assert(!service.Snapshot().capabilities.lastSuccessful);
      assert(service.RequestRefresh());
      Wait([&] { return queries == 2 && !service.Snapshot().capabilities.refreshing; });
    }
    const auto first = service.Snapshot().capabilities;
    const bool valid = scenario != "monitor-capabilities-invalid" &&
                       scenario != "monitor-capabilities-empty";
    assert(first.detected.valid == valid);
    if (valid)
    {
      assert(first.detected.codecs[0] == AudioCapability::SUPPORTED);
      assert(first.lastSuccessful && first.lastSuccessful->valid);
      const bool edid = scenario == "monitor-capabilities-edid";
      assert(first.detected.codecs[1] ==
             (edid ? AudioCapability::UNSUPPORTED : AudioCapability::SUPPORTED));
      assert(edid ? first.detected.reason.empty() :
             first.detected.reason.find("Native HDMI audio capabilities") != std::string::npos);
      assert(service.EvaluatePolicy(AudioCodec::AC3, true, true).enabled);
      assert(service.EvaluatePolicy(AudioCodec::EAC3, true, true).enabled == !edid);
      if (scenario == "monitor-capabilities-retry")
      {
        assert(GetPcmChannelLimitPS5(first.detected) == 2);
        Wait([&] { return queries >= 2 && !service.Snapshot().capabilities.refreshing &&
                          notifications == 2; });
        const auto recovered = service.Snapshot().capabilities;
        assert(GetPcmChannelLimitPS5(recovered.detected) == 8);
        assert(recovered.detected.reason.empty());
        const auto polls = counterQueries.load();
        Wait([&] { return counterQueries > polls; });
        assert(queries == 2 && notifications == 2);
      }
      if (scenario == "monitor-capabilities-backoff")
      {
        const auto started = std::chrono::steady_clock::now();
        Wait([&] { return queries == 3 && !service.Snapshot().capabilities.refreshing; },
             std::chrono::seconds(8));
        assert(std::chrono::steady_clock::now() - started >= std::chrono::milliseconds(5900));
        assert(service.Snapshot().capabilities.detected.valid && notifications == 1);
        const auto polls = counterQueries.load();
        Wait([&] { return counterQueries > polls; });
        assert(queries == 3 && notifications == 1);
      }
      if (scenario == "monitor-capabilities-pcm-change")
      {
        Wait([&] { return notifications == 1; });
        assert(service.RequestRefresh());
        Wait([&] { return notifications == 2; });
        const auto changed = service.Snapshot().capabilities;
        assert(changed.detected.codecs == first.detected.codecs);
        assert(changed.detected.descriptors != first.detected.descriptors);
        assert(changed.detected.descriptors[0].channels == 8);
        assert(changed.detected.descriptors[0].sampleRates == 0x54);
        assert(changed.detected.descriptors[0].detail == 4);
        assert(service.RequestRefresh());
        Wait([&] { return queries == 3 && !service.Snapshot().capabilities.refreshing; });
        assert(notifications == 2);
        auto policies = changed.policies;
        policies.fill(AudioCodecPolicy::FORCE_OFF);
        assert(service.SetPolicies(policies) == AudioCapabilitySettingResult::APPLIED);
        assert(notifications == 3 && service.Snapshot().capabilities.policies == policies);
        policies.back() = static_cast<AudioCodecPolicy>(42);
        assert(service.SetPolicies(policies) == AudioCapabilitySettingResult::INVALID_POLICY);
        assert(notifications == 3);
      }
      if (scenario == "monitor-capabilities-loss")
      {
        assert(service.RequestRefresh());
        Wait([&] { return queries == 2 && !service.Snapshot().capabilities.refreshing; });
        const auto failed = service.Snapshot().capabilities;
        assert(!failed.detected.valid && failed.lastSuccessful->valid);
        assert(failed.detected.codecs[0] == AudioCapability::UNKNOWN);
        assert(!service.EvaluatePolicy(AudioCodec::AC3, true, true).enabled);
      }
    }
    else
    {
      assert(!first.lastSuccessful);
      for (auto capability : first.detected.codecs)
        assert(capability == AudioCapability::UNKNOWN);
    }
    service.Stop();
    for (std::size_t index = 0; index < first.native.size(); ++index)
      assert(first.native[index] == NativeAudioSupport::VERIFIED);
    return 0;
  }
  if (scenario.starts_with("notification-"))
  {
    std::atomic<unsigned int> notifications{0};
    CAudioCapabilityServicePS5* observed = nullptr;
    CAudioCapabilityServicePS5 service([&] {
      assert(observed);
      // The notification must be delivered after publication and without the service lock.
      const auto snapshot = observed->Snapshot().capabilities;
      assert(observed->EvaluatePolicy(AudioCodec::AC3, true, true).enabled ==
             (snapshot.policies[0] == AudioCodecPolicy::FORCE_ON));
      assert(snapshot.policies[0] == AudioCodecPolicy::FORCE_ON ||
             snapshot.policies[0] == AudioCodecPolicy::FORCE_OFF);
      ++notifications;
      if (scenario == "notification-stop" ||
          (scenario == "notification-policy-stop" && notifications == 2))
      {
        std::unique_lock lock(queryMutex);
        queryEntered = true;
        queryEvent.notify_all();
        queryEvent.wait(lock, [] { return releaseQuery; });
      }
    });
    observed = &service;
    assert(service.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_ON) ==
           AudioCapabilitySettingResult::APPLIED);
    assert(notifications == 0 && service.Start());
    Wait([&] { return notifications == 1; });
    if (scenario == "notification-stop" || scenario == "notification-policy-stop")
    {
      std::thread update;
      if (scenario == "notification-policy-stop")
      {
        update = std::thread([&] {
          assert(service.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_OFF) ==
                 AudioCapabilitySettingResult::APPLIED);
        });
      }
      Wait([] { std::lock_guard lock(queryMutex); return queryEntered; });
      std::atomic<bool> stopped{false};
      std::thread shutdown([&] { service.Stop(); stopped = true; });
      Wait([] { return joining > 0; });
      assert(!stopped);
      {
        std::lock_guard lock(queryMutex);
        releaseQuery = true;
      }
      queryEvent.notify_all();
      if (update.joinable())
        update.join();
      shutdown.join();
      assert(stopped && queries == 1);
      assert(notifications == (scenario == "notification-policy-stop" ? 2u : 1u));
      return 0;
    }
    const auto request = service.Snapshot().capabilities.request;
    assert(service.RequestRefresh());
    Wait([&] {
      const auto snapshot = service.Snapshot().capabilities;
      return snapshot.request > request && !snapshot.refreshing;
    });
    assert(notifications == 1 && queries == 2);
    assert(service.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_ON) ==
           AudioCapabilitySettingResult::APPLIED);
    assert(service.SetPolicy(AudioCodec::AC3, static_cast<AudioCodecPolicy>(42)) ==
           AudioCapabilitySettingResult::INVALID_POLICY);
    assert(service.SetPolicy(static_cast<AudioCodec>(42), AudioCodecPolicy::FORCE_OFF) ==
           AudioCapabilitySettingResult::INVALID_CODEC);
    assert(service.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_OFF) ==
           AudioCapabilitySettingResult::APPLIED);
    Wait([&] { return notifications == 2; });
    assert(queries == 2);
    assert(service.ConnectionChanged());
    Wait([] { std::lock_guard lock(queryMutex); return queryEntered; });
    assert(notifications == 2);
    assert(!service.Snapshot().capabilities.detected.valid);
    if (scenario == "notification-basic")
    {
      for (unsigned int i = 0; i < 20; ++i)
      {
        assert(service.SetPolicy(AudioCodec::AC3, i % 2 == 0 ?
            AudioCodecPolicy::FORCE_ON : AudioCodecPolicy::FORCE_OFF) ==
            AudioCapabilitySettingResult::APPLIED);
      }
      assert(notifications == 22);
    }
    {
      std::lock_guard lock(queryMutex);
      releaseQuery = true;
    }
    queryEvent.notify_all();
    if (scenario == "notification-retry")
    {
      Wait([&] { return !service.Snapshot().capabilities.refreshing; });
      Wait([&] { return notifications == 3; });
      assert(!service.Snapshot().capabilities.detected.valid && notifications == 3);
    }
    Wait([&] { return service.Snapshot().capabilities.detected.valid; });
    Wait([&] { return notifications == (scenario == "notification-basic" ? 23u : 4u); });
    assert(queries == (scenario == "notification-retry" ? 4u : 3u));
    assert(service.Snapshot().capabilities.policies[0] == AudioCodecPolicy::FORCE_OFF);
    service.Stop();
    const auto stoppedNotifications = notifications.load();
    assert(service.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_ON) ==
           AudioCapabilitySettingResult::APPLIED);
    assert(!service.ConnectionChanged() && notifications == stoppedNotifications);
    return 0;
  }
  if (scenario.starts_with("watcher-"))
  {
    std::atomic<unsigned int> notifications{0};
    CAudioCapabilityServicePS5 service([&] { ++notifications; });
    service.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_ON);
    const auto started = std::chrono::steady_clock::now();
    assert(service.Start());
    Wait([&] { return !service.Snapshot().capabilities.refreshing; });
    const auto first = service.Snapshot().capabilities;
    if (scenario == "watcher-edid-retry")
    {
      assert(!first.detected.valid && !first.lastSuccessful);
      Wait([&] { return service.Snapshot().capabilities.detected.valid; });
      const auto recovered = service.Snapshot().capabilities;
      assert(recovered.generation == first.generation && recovered.request > first.request);
      assert(recovered.lastSuccessful->valid && queries == 2 && connectionCounter == 1);
      assert(recovered.policies[0] == AudioCodecPolicy::FORCE_ON);
      assert(service.EvaluatePolicy(AudioCodec::AC3, true, true).enabled);
      const auto polls = counterQueries.load();
      Wait([&] { return counterQueries > polls; });
      assert(queries == 2);
      return 0;
    }
    if (scenario == "watcher-edid-backoff")
    {
      assert(!first.detected.valid && !first.lastSuccessful);
      Wait([&] {
        const auto snapshot = service.Snapshot().capabilities;
        return snapshot.request == first.request + 2 && !snapshot.refreshing;
      }, std::chrono::seconds(8));
      assert(std::chrono::steady_clock::now() - started >= std::chrono::milliseconds(5900));
      assert(queries == 3 && !service.Snapshot().capabilities.detected.valid);
      assert(notifications == 0);
      const auto polls = counterQueries.load();
      Wait([&] { return counterQueries > polls; });
      assert(queries == 3);
      const auto requested = std::chrono::steady_clock::now();
      assert(service.RequestRefresh());
      Wait([&] { return service.Snapshot().capabilities.detected.valid; });
      Wait([&] { return notifications == 1; });
      assert(std::chrono::steady_clock::now() - requested < std::chrono::seconds(2));
      assert(queries == 4 && connectionCounter == 1);
      assert(service.Snapshot().capabilities.policies[0] == AudioCodecPolicy::FORCE_ON);
      return 0;
    }
    if (scenario == "watcher-edid-connection")
    {
      assert(first.detected.valid && first.lastSuccessful->valid);
      ++connectionCounter;
      Wait([&] {
        const auto snapshot = service.Snapshot().capabilities;
        return snapshot.generation > first.generation && !snapshot.refreshing;
      });
      const auto failed = service.Snapshot().capabilities;
      assert(!failed.detected.valid && failed.lastSuccessful->valid);
      assert(service.EvaluatePolicy(AudioCodec::AC3, true, true).enabled);
      assert(!EvaluateAudioPolicy(AudioCodecPolicy::AUTO, failed.detected.codecs[0],
                                 failed.native[0], true, true).enabled);
      Wait([&] { return service.Snapshot().capabilities.detected.valid; });
      const auto recovered = service.Snapshot().capabilities;
      assert(recovered.generation == failed.generation && recovered.request > failed.request);
      assert(queries == 3 && connectionCounter == 2);
      assert(recovered.policies[0] == AudioCodecPolicy::FORCE_ON);
      return 0;
    }
    if (scenario == "watcher-edid-stale")
    {
      assert(!first.detected.valid && !first.lastSuccessful);
      Wait([] { std::lock_guard lock(queryMutex); return queryEntered; });
      assert(service.RequestRefresh());
      const auto requested = service.Snapshot().capabilities.request;
      {
        std::lock_guard lock(queryMutex);
        releaseQuery = true;
      }
      queryEvent.notify_all();
      Wait([&] { return service.Snapshot().capabilities.detected.valid; });
      assert(service.Snapshot().capabilities.request == requested && queries == 3);
      const auto polls = counterQueries.load();
      Wait([&] { return counterQueries > polls; });
      assert(queries == 3);
      return 0;
    }
    if (scenario == "watcher-race" || scenario == "watcher-retry")
    {
      assert(!first.detected.valid && !first.lastSuccessful);
      assert(service.RequestRefresh());
      Wait([&] { return !service.Snapshot().capabilities.refreshing; });
      assert(service.Snapshot().capabilities.detected.valid);
      assert(queries == 2);
      return 0;
    }
    if (scenario == "watcher-shutdown" || scenario == "watcher-edid-shutdown")
    {
      assert(first.detected.valid == (scenario == "watcher-shutdown"));
      Wait([] { std::lock_guard lock(queryMutex); return queryEntered; });
      std::atomic<bool> stopped{false};
      std::thread shutdown([&] { service.Stop(); stopped = true; });
      Wait([] { return joining > 0; });
      assert(!stopped);
      {
        std::lock_guard lock(queryMutex);
        releaseQuery = true;
      }
      queryEvent.notify_all();
      shutdown.join();
      assert(stopped && queries == 1);
      assert(!service.Snapshot().capabilities.detected.valid);
      return 0;
    }
    assert(first.detected.valid && first.lastSuccessful->valid);
    Wait([&] { return notifications == 1; });
    if (scenario == "watcher-counter-refresh-failure" ||
        scenario == "watcher-counter-change-failure")
    {
      assert(service.RequestRefresh());
      Wait([&] { return queries >= 2 && !service.Snapshot().capabilities.refreshing; });
      const auto retained = service.Snapshot().capabilities;
      const bool changed = scenario == "watcher-counter-change-failure";
      assert(retained.detected.valid == !changed);
      assert((retained.generation > first.generation) == changed);
      assert(GetPcmChannelLimitPS5(retained.detected) == 2);
      Wait([&] { return notifications == (changed ? 2u : 1u); });
      Wait([&] { return queries >= 3 && !service.Snapshot().capabilities.refreshing; });
      const auto recovered = service.Snapshot().capabilities;
      assert(recovered.detected.valid);
      assert(GetPcmChannelLimitPS5(recovered.detected) == 8);
      assert(recovered.generation == retained.generation + (changed ? 1u : 0u));
      Wait([&] { return notifications == (changed ? 3u : 2u); });
      return 0;
    }
    if (scenario == "watcher-transient-failure")
    {
      counterFailure = true;
      Wait([] { std::lock_guard lock(queryMutex); return queryEntered; });
      const auto retained = service.Snapshot().capabilities;
      assert(retained.detected.valid && retained.generation == first.generation);
      assert(notifications == 1 && queries == 1);
      counterFailure = false;
      {
        std::lock_guard lock(queryMutex);
        releaseQuery = true;
      }
      queryEvent.notify_all();
      const auto polls = counterQueries.load();
      Wait([&] { return counterQueries > polls; });
      assert(service.Snapshot().capabilities.generation == first.generation);
      assert(notifications == 1 && queries == 1);
      return 0;
    }
    if (scenario == "watcher-pcm-change")
    {
      assert(GetPcmChannelLimitPS5(first.detected) == 2);
      for (const auto channels : {8u, 2u})
      {
        const auto previous = notifications.load();
        ++connectionCounter;
        Wait([&] { return notifications > previous; });
        const auto changed = service.Snapshot().capabilities;
        assert(!changed.refreshing && GetPcmChannelLimitPS5(changed.detected) == channels);
        assert(notifications == previous + 1);
      }
      assert(queries == 3);
      return 0;
    }
    if (scenario == "watcher-change" || scenario == "watcher-change-stop")
    {
      ++connectionCounter;
      Wait([] { std::lock_guard lock(queryMutex); return queryEntered; });
      const auto pending = service.Snapshot().capabilities;
      assert(pending.refreshing && !pending.detected.valid);
      assert(notifications == 1);
      assert(pending.lastSuccessful->valid && pending.generation > first.generation);
      assert(pending.policies[0] == AudioCodecPolicy::FORCE_ON);
      std::thread shutdown;
      if (scenario == "watcher-change-stop")
      {
        shutdown = std::thread([&] { service.Stop(); });
        Wait([] { return joining > 0; });
      }
      {
        std::lock_guard lock(queryMutex);
        releaseQuery = true;
      }
      queryEvent.notify_all();
      if (shutdown.joinable())
      {
        shutdown.join();
        assert(notifications == 1 && !service.Snapshot().capabilities.detected.valid);
        return 0;
      }
    }
    else
    {
      assert(scenario == "watcher-failure");
      counterFailure = true;
      Wait([&] { return !service.Snapshot().capabilities.detected.valid; });
      const auto failed = service.Snapshot().capabilities;
      assert(failed.generation > first.generation && failed.lastSuccessful->valid);
      assert(failed.policies[0] == AudioCodecPolicy::FORCE_ON);
      Wait([&] { return notifications == 2; });
      const auto polls = counterQueries.load();
      Wait([&] { return counterQueries > polls; });
      assert(service.Snapshot().capabilities.generation == failed.generation);
      assert(notifications == 2);
      counterFailure = false;
      assert(service.RequestRefresh());
    }
    Wait([&] { return !service.Snapshot().capabilities.refreshing; });
    assert(service.Snapshot().capabilities.detected.valid && queries == 2);
    assert(service.EvaluatePolicy(AudioCodec::AC3, true, true).enabled);
    return 0;
  }
  if (scenario == "unbound")
  {
    assert(ProbeAudioMonitorPS5() == AudioMonitorProbeResult::BINDING_UNAVAILABLE);
    assert(initializations == 0 && queries == 0 && errors == 1);
    return 0;
  }
  if (scenario == "inactive")
  {
    CAudioCapabilityServicePS5 service;
    assert(!service.RequestRefresh());
    service.Stop();
    assert(!service.Start());
    assert(initializations == 0 && queries == 0 && errors == 2);
    return 0;
  }
  if (scenario == "coalescing" || scenario == "connection")
  {
    unsetenv("KODI_PS5_DEBUG");
    CAudioCapabilityServicePS5 service;
    assert(service.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_ON) ==
           AudioCapabilitySettingResult::APPLIED);
    assert(service.Start());
    Wait([] { std::lock_guard lock(queryMutex); return queryEntered; });
    const auto first = service.Snapshot();
    for (unsigned int i = 0; i < 20; ++i) assert(service.RequestRefresh());
    if (scenario == "connection") assert(service.ConnectionChanged());
    const auto pending = service.Snapshot();
    assert(pending.capabilities.refreshing);
    assert(pending.capabilities.request > first.capabilities.request);
    assert(pending.capabilities.generation ==
           first.capabilities.generation + (scenario == "connection" ? 1 : 0));
    assert(pending.monitor.status == AudioMonitorProbeResult::NOT_QUERIED);
    {
      std::lock_guard lock(queryMutex);
      releaseQuery = true;
    }
    queryEvent.notify_all();
    Wait([&] { return !service.Snapshot().capabilities.refreshing; });
    const auto result = service.Snapshot();
    assert(queries == 2 && result.monitor.status == AudioMonitorProbeResult::SUCCESS);
    assert(result.monitor.records.at(0).at(0) == 2);
    assert(result.lastSuccessfulMonitor->records.at(0).at(0) == 2);
    assert(result.capabilities.policies[0] == AudioCodecPolicy::FORCE_ON);
    assert(!result.capabilities.detected.valid && !result.capabilities.lastSuccessful);
    for (const auto codec : result.capabilities.detected.codecs)
      assert(codec == AudioCapability::UNKNOWN);
    return 0;
  }
  if (scenario == "failed-refresh")
  {
    CAudioCapabilityServicePS5 service;
    assert(service.Start());
    Wait([&] { return !service.Snapshot().capabilities.refreshing; });
    auto first = service.Snapshot();
    assert(first.monitor.status == AudioMonitorProbeResult::SUCCESS);
    first.monitor.records.at(0).at(0) = 99;
    assert(service.Snapshot().monitor.records.at(0).at(0) == 1);
    service.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_ON);
    assert(service.RequestRefresh());
    Wait([&] { return !service.Snapshot().capabilities.refreshing; });
    const auto failed = service.Snapshot();
    assert(failed.monitor.status == AudioMonitorProbeResult::QUERY_FAILED);
    assert(failed.monitor.records.empty() && !failed.monitor.reason.empty());
    assert(failed.lastSuccessfulMonitor->records.at(0).at(0) == 1);
    assert(!failed.capabilities.detected.valid);
    assert(failed.capabilities.policies[0] == AudioCodecPolicy::FORCE_ON);
    assert(EvaluateAudioPolicy(failed.capabilities.policies[0],
                               failed.capabilities.detected.codecs[0],
                               failed.capabilities.native[0], true, true).enabled);
    return 0;
  }
  if (scenario == "edid-success" || scenario == "edid-failed-refresh")
  {
    CAudioCapabilityServicePS5 service;
    assert(service.Start());
    Wait([&] { return !service.Snapshot().capabilities.refreshing; });
    const auto first = service.Snapshot().capabilities;
    assert(first.detected.valid && first.detected.codecs[0] == AudioCapability::SUPPORTED);
    assert(first.lastSuccessful && first.lastSuccessful->valid);
    assert(first.native[0] == NativeAudioSupport::VERIFIED);
    assert(service.SetPolicy(AudioCodec::AC3, AudioCodecPolicy::FORCE_ON) ==
           AudioCapabilitySettingResult::APPLIED);
    assert(service.RequestRefresh());
    Wait([&] { return !service.Snapshot().capabilities.refreshing; });
    const auto latest = service.Snapshot().capabilities;
    assert(latest.detected.valid == (scenario == "edid-success"));
    assert(latest.lastSuccessful->codecs[0] == AudioCapability::SUPPORTED);
    assert(latest.policies[0] == AudioCodecPolicy::FORCE_ON);
    assert(EvaluateAudioPolicy(latest.policies[0], latest.detected.codecs[0],
                               latest.native[0], true, true).enabled);
    return 0;
  }
  if (scenario == "lifetime" || scenario == "destruction" || scenario == "concurrent-stop")
  {
    auto service = std::make_unique<CAudioCapabilityServicePS5>();
    assert(service->Start());
    {
      std::unique_lock lock(queryMutex);
      assert(queryEvent.wait_for(lock, std::chrono::seconds(3), [] { return queryEntered; }));
    }
    assert(service->Start()); // Must not issue a second startup query.
    std::atomic<unsigned int> stopped{0};
    std::thread shutdown([&]
    {
      if (scenario == "destruction")
        service.reset();
      else
        service->Stop();
      ++stopped;
    });
    std::thread otherShutdown;
    if (scenario == "concurrent-stop")
      otherShutdown = std::thread([&] { service->Stop(); ++stopped; });
    Wait([] { return joining.load() != 0; });
    assert(!stopped);
    {
      std::lock_guard lock(queryMutex);
      releaseQuery = true;
    }
    queryEvent.notify_all();
    shutdown.join();
    if (otherShutdown.joinable()) otherShutdown.join();
    assert(stopped == (scenario == "concurrent-stop" ? 2u : 1u));
    assert(initializations == 1 && queries == 1 && completed == 1);
    assert(errors == 0);
    return 0;
  }
  if (scenario == "concurrent-init")
  {
    std::array<std::thread, 8> workers;
    for (auto& worker : workers)
      worker = std::thread([] { assert(InitializeAudioOutPS5() == 0); });
    for (auto& worker : workers) worker.join();
    assert(initializations == 1 && queries == 0);
    return 0;
  }
  if (scenario == "retry")
  {
    assert(ProbeAudioMonitorPS5() == AudioMonitorProbeResult::INITIALIZATION_FAILED);
    assert(ProbeAudioMonitorPS5() == AudioMonitorProbeResult::SUCCESS);
    assert(initializations == 2 && queries == 1 && errors == 1);
    return 0;
  }

  const auto query = QueryAudioMonitorPS5();
  const auto result = query.status;
  assert(initializations == 1);
  if (scenario == "init-failure")
  {
    assert(result == AudioMonitorProbeResult::INITIALIZATION_FAILED && queries == 0);
  }
  else
  {
    assert(queries == 1);
    if (scenario == "before-guard" || scenario == "after-guard")
      assert(result == AudioMonitorProbeResult::BUFFER_CORRUPTED);
    else if (scenario == "query-failure" || scenario == "positive-result")
      assert(result == AudioMonitorProbeResult::QUERY_FAILED);
    else if (scenario == "over-capacity")
      assert(result == AudioMonitorProbeResult::INVALID_DATA);
    else
    {
      assert(result == AudioMonitorProbeResult::SUCCESS);
      assert(records == (scenario == "empty" ? 0 : scenario == "maximum" ? 16 : 1));
      assert(query.records.size() == records && !query.reason.empty());
      if (!query.records.empty())
        assert((query.records.front() == std::array<uint8_t, 8>{1,2,3,4,5,6,7,8}));
      assert(errors == 0 && completed == 1);
      assert(InitializeAudioOutPS5() == 0 && initializations == 1);
      return 0;
    }
  }
  assert(errors >= 1 && completed == 0 && records == 0);
  assert(query.records.empty() && !query.reason.empty());
}
"""

EDID_HARNESS = r"""
#include "platform/ps5/audio/AudioEdidPS5.h"
#include "utils/log.h"
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <cstring>
#include <string>
#include <thread>
using namespace KODI::PLATFORM::PS5;
std::string scenario;
std::atomic<int> initializations{0}, queries{0}, active{0}, maximumActive{0};
std::atomic<int> counterQueries{0};

#ifndef UNBOUND_INIT
extern "C" int32_t sceAvSettingInit()
{
  const int attempt = ++initializations;
  return scenario == "init-failure" || scenario == "counter-init-failure" ||
         ((scenario == "retry" || scenario == "counter-retry") && attempt == 1) ? -1 : 0;
}
#endif
#ifndef UNBOUND_QUERY
extern "C" int32_t sceAvSettingGetHdmiRawEdid(void* destination)
{
  ++queries;
  const int concurrent = ++active;
  maximumActive.store(std::max(maximumActive.load(), concurrent));
  std::this_thread::yield();
  auto* data = static_cast<uint8_t*>(destination);
  assert(reinterpret_cast<uintptr_t>(data) % 64 == 0);
  for (int i = 0; i < 513; ++i) assert(data[i] == 0);
  data[0] = 2;
  const std::array<uint8_t, 8> header{0,255,255,255,255,255,255,0};
  std::copy(header.begin(), header.end(), data + 1);
  data[19] = 1; data[20] = 4; data[21] = 0x80; data[127] = 1;
  data[129] = 2; data[130] = 3; data[131] = 8;
  data[133] = 0x23; data[134] = (2 << 3) | 5; data[135] = 4; data[136] = 80;
  for (int offset : {1,129})
  {
    unsigned int sum = 0;
    for (int i = 0; i < 127; ++i) sum += data[offset+i];
    data[offset+127] = static_cast<uint8_t>(0u-sum);
  }
  if (scenario == "empty") data[0] = 0;
  if (scenario == "count") data[0] = 5;
  if (scenario == "truncated") data[0] = 1;
  if (scenario == "checksum") data[136] ^= 1;
  if (scenario == "before-guard") data[-1] = 0;
  if (scenario == "after-guard") data[513] = 0;
  --active;
  return scenario == "query-failure" ? -1 : scenario == "positive-result" ? 1 : 0;
}
#endif
#ifndef UNBOUND_COUNTER
extern "C" int32_t sceAvSettingGetHdmiConnectDisconnectNum(void* destination, uint8_t reset)
{
  ++counterQueries;
  assert(reset == 0);
  const int concurrent = ++active;
  maximumActive.store(std::max(maximumActive.load(), concurrent));
  std::this_thread::yield();
  auto* data = static_cast<uint8_t*>(destination);
  assert(reinterpret_cast<uintptr_t>(data) % 64 == 0);
  for (int i = 0; i < 8; ++i) assert(data[i] == 0);
  const HdmiConnectionCounters counters{0x89abcdef, 0xfedcba98};
  std::memcpy(data, counters.data(), 8);
  if (scenario == "counter-before-guard") data[-1] = 0;
  if (scenario == "counter-after-guard") data[8] = 0;
  --active;
  return scenario == "counter-failure" ? -1 : scenario == "counter-positive" ? 1 : 0;
}
#endif
void Check(const HdmiAudioCapabilities& result, bool valid)
{
  assert(result.valid == valid);
  if (valid)
  {
    assert(result.codecs[0] == AudioCapability::SUPPORTED);
    assert(result.descriptors.size() == 1);
    assert(!EvaluateAudioPolicy(AudioCodecPolicy::FORCE_ON, result.codecs[0],
                               NativeAudioSupport::UNAVAILABLE, true, true).enabled);
  }
  else
  {
    assert(!result.reason.empty() && result.descriptors.empty());
    for (auto codec : result.codecs) assert(codec == AudioCapability::UNKNOWN);
  }
}
int main(int argc, char** argv)
{
  assert(argc == 2); scenario = argv[1];
  if (scenario.starts_with("counter-"))
  {
    if (scenario == "counter-concurrent")
    {
      std::array<std::thread, 8> threads;
      for (std::size_t index = 0; index < threads.size(); ++index)
        threads[index] = std::thread([index]
        {
          if (index % 2) Check(QueryAudioEdidPS5(), true);
          else assert(QueryHdmiConnectionCountersPS5());
        });
      for (auto& thread : threads) thread.join();
      assert(initializations == 1 && queries == 4 && counterQueries == 4 && maximumActive == 1);
      return 0;
    }
    const auto counters = QueryHdmiConnectionCountersPS5();
    if (scenario == "counter-success")
    {
      assert((counters == HdmiConnectionCounters{0x89abcdef, 0xfedcba98}));
      Check(QueryAudioEdidPS5(), true);
      assert(initializations == 1 && counterQueries == 1 && queries == 1);
    }
    else if (scenario == "counter-retry")
    {
      assert(!counters);
      assert(QueryHdmiConnectionCountersPS5());
      assert(initializations == 2 && counterQueries == 1);
    }
    else
    {
      assert(!counters);
      if (scenario == "counter-unbound" || scenario == "counter-init-failure")
        assert(counterQueries == 0);
      else
        assert(counterQueries == 1);
    }
    return 0;
  }
  if (scenario == "unbound")
  {
    Check(QueryAudioEdidPS5(), false);
    assert(initializations == 0 && queries == 0);
    return 0;
  }
  if (scenario == "concurrent")
  {
    std::array<std::thread, 8> threads;
    for (auto& thread : threads) thread = std::thread([] { Check(QueryAudioEdidPS5(), true); });
    for (auto& thread : threads) thread.join();
    assert(initializations == 1 && queries == 8 && maximumActive == 1);
    return 0;
  }
  if (scenario == "retry")
  {
    Check(QueryAudioEdidPS5(), false);
    Check(QueryAudioEdidPS5(), true);
    assert(initializations == 2 && queries == 1);
    return 0;
  }
  Check(QueryAudioEdidPS5(), scenario == "success");
  if (scenario == "success")
  {
    Check(QueryAudioEdidPS5(), true);
    assert(initializations == 1 && queries == 2);
  }
  if (scenario == "init-failure") assert(queries == 0);
}
"""


class AudioMonitorTests(unittest.TestCase):
    def test_native_edid_query(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            (path / "utils").mkdir()
            (path / "utils/log.h").write_text(LOG)
            (path / "edid.cpp").write_text(EDID_HARNESS)
            weak = path / "weak.h"
            weak.write_text('#include <cstdint>\n'
                            'extern "C" int32_t sceAvSettingInit() __attribute__((weak));\n'
                            'extern "C" int32_t sceAvSettingGetHdmiRawEdid(void*) '
                            '__attribute__((weak));\n'
                            'extern "C" int32_t sceAvSettingGetHdmiConnectDisconnectNum(void*, uint8_t) '
                            '__attribute__((weak));\n')
            output = path / "edid"
            command = [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror", "-pthread",
                       "-fsanitize=address,undefined", "-g", "-I" + str(path),
                       "-I" + str(ROOT / "xbmc"), str(path / "edid.cpp"),
                       str(ROOT / "xbmc/platform/ps5/audio/AudioEdidPS5.cpp"),
                       str(ROOT / "xbmc/platform/ps5/audio/AudioCapabilitiesPS5.cpp"),
                       "-o", str(output)]
            subprocess.run(command, check=True)
            for scenario in ("success", "init-failure", "retry", "query-failure",
                             "positive-result", "empty", "count", "truncated", "checksum",
                             "before-guard", "after-guard", "concurrent",
                             "counter-success", "counter-init-failure", "counter-retry",
                             "counter-before-guard", "counter-after-guard", "counter-failure",
                             "counter-positive", "counter-concurrent"):
                with self.subTest(scenario=scenario):
                    subprocess.run([str(output), scenario], check=True, timeout=15)
            for missing in ("UNBOUND_INIT", "UNBOUND_QUERY"):
                subprocess.run(command + ["-D" + missing, "-include", str(weak)], check=True)
                subprocess.run([str(output), "unbound"], check=True, timeout=15)
                if missing == "UNBOUND_INIT":
                    subprocess.run([str(output), "counter-unbound"], check=True, timeout=15)
            subprocess.run(command + ["-DUNBOUND_COUNTER", "-include", str(weak)], check=True)
            subprocess.run([str(output), "counter-unbound"], check=True, timeout=15)

    def test_native_query_and_service_lifetime(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            fixtures = {
                "utils/log.h": LOG,
                "audio-monitor.cpp": HARNESS,
                "unbound-monitor.h":
                    '#include <cstdint>\nextern "C" int32_t sceAudioOutSysGetHdmiMonitorInfo'
                    '(int32_t, void*, uint32_t) __attribute__((weak));\n',
            }
            for name, text in fixtures.items():
                target = path / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            output = path / "audio-monitor"
            command = [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror", "-pthread",
                 "-fsanitize=address,undefined", "-g",
                 "-I" + str(path), "-I" + str(ROOT / "xbmc"),
                 str(path / "audio-monitor.cpp"),
                 str(ROOT / "xbmc/platform/ps5/audio/AudioMonitorPS5.cpp"),
                 str(ROOT / "xbmc/platform/ps5/audio/AudioCapabilityServicePS5.cpp"),
                 str(ROOT / "xbmc/platform/ps5/audio/AudioCapabilitiesPS5.cpp"),
                 "-o", str(output)]
            subprocess.run(command, check=True)
            for scenario in (
                "success", "empty", "maximum", "over-capacity", "init-failure",
                "query-failure", "positive-result", "before-guard", "after-guard",
                "retry", "concurrent-init", "inactive", "lifetime", "destruction",
                "concurrent-stop", "coalescing", "connection", "failed-refresh",
                "edid-success", "edid-failed-refresh",
                "monitor-capabilities", "monitor-capabilities-edid",
                "monitor-capabilities-race", "monitor-capabilities-loss",
                "monitor-capabilities-pcm-change", "monitor-capabilities-retry",
                "monitor-capabilities-backoff",
                "monitor-capabilities-invalid", "monitor-capabilities-empty",
                "watcher-change", "watcher-failure", "watcher-race", "watcher-retry",
                "watcher-shutdown",
                "watcher-edid-retry", "watcher-edid-backoff", "watcher-edid-connection",
                "watcher-edid-stale", "watcher-edid-shutdown",
                "watcher-transient-failure", "watcher-counter-refresh-failure", "watcher-pcm-change",
                "watcher-counter-change-failure", "watcher-change-stop",
                "notification-basic", "notification-retry", "notification-stop",
                "notification-policy-stop",
            ):
                with self.subTest(scenario=scenario):
                    subprocess.run([str(output), scenario], check=True, timeout=15)
            subprocess.run(
                command + ["-DTEST_UNBOUND_MONITOR", "-include", str(path / "unbound-monitor.h")],
                check=True,
            )
            subprocess.run([str(output), "unbound"], check=True, timeout=15)


if __name__ == "__main__":
    unittest.main()
