#!/usr/bin/env python3
"""Exercise actual player policy-transition methods and event subscriptions."""
# SPDX-License-Identifier: GPL-2.0-or-later

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import ps5_test_paths

ROOT = ps5_test_paths.ROOT

HARNESS = r"""
#include "utils/EventStream.h"
#include <atomic>
#include <cassert>
#include <memory>
#include <string>
#include <utility>

constexpr int LOGERROR = 1, LOGINFO = 2, LOGDEBUG = 3, SYNC_RESAMPLE = 4;
struct CLog { template<class... T> static void Log(T&&...) {} };
enum MsgQueueReturnCode { MSGQ_OK, MSGQ_ERROR };
#define MSGQ_IS_ERROR(x) ((x) == MSGQ_ERROR)
struct CDVDMsg
{
  enum Message { PLAYER_AUDIO_RECONFIGURE, PLAYER_AVCHANGE, GENERAL_FLUSH };
  explicit CDVDMsg(Message type) : type(type) {}
  virtual ~CDVDMsg() = default;
  Message type;
};
struct CDVDMsgBool : CDVDMsg
{
  CDVDMsgBool(Message type, bool) : CDVDMsg(type) {}
};
struct Queue
{
  std::vector<std::shared_ptr<CDVDMsg>> messages;
  bool fail = false;
  MsgQueueReturnCode Put(std::shared_ptr<CDVDMsg> msg, int = 0)
  {
    if (fail) return MSGQ_ERROR;
    messages.push_back(std::move(msg));
    return MSGQ_OK;
  }
  void Flush() { messages.clear(); }
};
struct AEAudioConfigurationChanged {};
struct CActiveAEControlProtocol { static constexpr int RECONFIGURE = 1, DEVICECHANGE = 2; };
struct CActiveAE
{
  struct Port { void SendOutMessage(int) {} } m_controlPort;
  CEventSource<AEAudioConfigurationChanged> m_audioConfigurationEvents;
  struct Settings { bool usesdtscorefallback = false; } m_settings;
  auto& AudioConfigurationEvents() { return m_audioConfigurationEvents; }
  bool liveConfiguration = false;
  bool SupportsAudioConfigurationChanges() { return liveConfiguration; }
  void OnSettingsChange();
  void DeviceChange();
  bool UsesDtsCoreFallback();
};
using IAE = CActiveAE;
struct CSettings
{
  static constexpr int SETTING_VIDEOPLAYER_USEDISPLAYASCLOCK = 1;
  static constexpr int SETTING_AUDIOOUTPUT_DTSHDCOREFALLBACK = 2;
  bool sync = false, coreFallback = false;
  bool GetBool(int id) const
  {
    return id == SETTING_VIDEOPLAYER_USEDISPLAYASCLOCK ? sync : coreFallback;
  }
};
struct SettingsComponent
{
  CSettings settings;
  CSettings* GetSettings() { return &settings; }
};
struct CServiceBroker
{
  static inline IAE engine;
  static inline SettingsComponent component;
  static IAE* GetActiveAE() { return &engine; }
  static SettingsComponent* GetSettingsComponent() { return &component; }
};
struct CAEStreamInfo
{
  enum DataType { STREAM_TYPE_NULL, STREAM_TYPE_AC3, STREAM_TYPE_DTSHD_CORE,
                  STREAM_TYPE_DTS_512, STREAM_TYPE_DTSHD_MA };
};
struct CDVDStreamInfo { int codec = 1, samplerate = 48000, profile = 0; };
struct CDVDAudioCodec
{
  explicit CDVDAudioCodec(bool passthrough) : passthrough(passthrough) {}
  bool NeedPassthrough() { return passthrough; }
  bool passthrough;
};
struct ProcessInfo
{
  bool realtime = false;
  bool IsRealtimeStream() { return realtime; }
  bool AllowDTSHDDecode() { return true; }
};
struct CDVDFactoryCodec
{
  static inline bool fail = false;
  static inline int calls = 0;
  static inline std::function<void()> duringCreate;
  static std::unique_ptr<CDVDAudioCodec> CreateAudioCodec(
      CDVDStreamInfo&, ProcessInfo&, bool allow, bool, CAEStreamInfo::DataType type)
  {
    ++calls;
    if (auto callback = std::exchange(duringCreate, {})) callback();
    if (fail) return {};
    return std::make_unique<CDVDAudioCodec>(allow && type != CAEStreamInfo::STREAM_TYPE_NULL);
  }
};
struct Sink
{
  CAEStreamInfo::DataType requested = CAEStreamInfo::STREAM_TYPE_NULL;
  int flushes = 0, destroys = 0, aborts = 0;
  CAEStreamInfo::DataType GetPassthroughStreamType(int, int, int) { return requested; }
  void Flush() { ++flushes; }
  void Destroy(bool finish) { assert(!finish); ++destroys; }
  void AbortAddPackets() { ++aborts; }
};
struct DVDAudioFrame
{
  void* data;
  int nb_frames, framesOut;
};
struct IDVDStreamPlayer { enum ESyncState { SYNC_STARTING, SYNC_INSYNC }; };
struct CVideoPlayerAudio
{
  Queue m_messageQueue, m_messageParent;
  IAE* m_configurationAudioEngine = nullptr;
  std::atomic<bool> m_audioReconfigurePending{false};
  std::unique_ptr<CDVDAudioCodec> m_pAudioCodec = std::make_unique<CDVDAudioCodec>(false);
  CAEStreamInfo::DataType m_passthroughStreamType = CAEStreamInfo::STREAM_TYPE_NULL;
  bool m_displayReset = false;
  ProcessInfo m_processInfo;
  Sink m_audioSink;
  CDVDStreamInfo m_streaminfo;
  int m_synctype = 0, m_prevsynctype = 8, updates = 0;
  double m_audioClock = 123456;
  IDVDStreamPlayer::ESyncState m_syncState = IDVDStreamPlayer::SYNC_INSYNC;
  struct Stats { int starts = 0; void Start() { ++starts; } } m_audioStats;
  void UpdatePlayerInfo() { ++updates; }
  void OnStartup();
  void OnExit();
  void QueueAudioReconfigure();
  void ReconfigureAudio(DVDAudioFrame&);
  void Flush(bool);
  void FlushMessages();
  bool SwitchCodecIfNeeded();
};
FUNCTIONS

void pump()
{
  CJobQueue::Run();
}
void consume(CVideoPlayerAudio& player, DVDAudioFrame& frame)
{
  auto messages = std::exchange(player.m_messageQueue.messages, {});
  for (const auto& msg : messages)
    if (msg->type == CDVDMsg::PLAYER_AUDIO_RECONFIGURE)
      player.ReconfigureAudio(frame);
}
#if defined(MANAGED_AUDIO_TEST)
int main()
{
  using T = CAEStreamInfo;
  auto& engine = CServiceBroker::engine;
  engine.liveConfiguration = true;
  CVideoPlayerAudio player;
  DVDAudioFrame frame{reinterpret_cast<void*>(1), 10, 2};
  player.OnStartup();
  assert(player.m_messageQueue.messages.size() == 1);
  consume(player, frame);
  assert(player.m_audioSink.destroys == 0 && frame.nb_frames == 10);

  // Latest policy wins; repeated notifications produce one player message.
  player.m_audioSink.requested = T::STREAM_TYPE_AC3;
  for (int i = 0; i < 50; ++i) engine.DeviceChange();
  pump();
  assert(player.m_messageQueue.messages.size() == 1);
  consume(player, frame);
  assert(player.m_pAudioCodec->NeedPassthrough());
  assert(player.m_audioSink.flushes == 1 && player.m_audioSink.destroys == 1);
  assert(frame.nb_frames == 0 && frame.framesOut == 0);
  assert(player.m_audioClock == 123456);
  assert(player.m_syncState == IDVDStreamPlayer::SYNC_STARTING);
  assert(player.m_messageParent.messages.back()->type == CDVDMsg::PLAYER_AVCHANGE);

  // An unrelated setting must not replace the current decoder or sink.
  auto* codec = player.m_pAudioCodec.get();
  engine.OnSettingsChange(); pump(); consume(player, frame);
  assert(player.m_pAudioCodec.get() == codec && player.m_audioSink.destroys == 1);
  for (int i = 0; i < 50; ++i)
  {
    player.m_audioSink.requested = T::STREAM_TYPE_NULL;
    engine.OnSettingsChange();
    player.m_audioSink.requested = T::STREAM_TYPE_AC3;
    engine.OnSettingsChange();
  }
  pump(); consume(player, frame);
  assert(player.m_pAudioCodec.get() == codec && player.m_audioSink.destroys == 1);

  // Notification delivery must not consult the previous AE fallback setting.
  CServiceBroker::component.settings.coreFallback = true;
  assert(engine.UsesDtsCoreFallback() && !engine.m_settings.usesdtscorefallback);
  engine.m_settings.usesdtscorefallback = true;
  CServiceBroker::component.settings.coreFallback = false;
  assert(!engine.UsesDtsCoreFallback());

  // A change during codec construction must schedule another recheck.
  CDVDFactoryCodec::duringCreate = [&] { engine.OnSettingsChange(); pump(); };
  engine.OnSettingsChange(); pump(); consume(player, frame);
  assert(player.m_messageQueue.messages.size() == 1);
  consume(player, frame);

  // HD/core passthrough transitions are changes even though both are RAW.
  player.m_audioSink.requested = T::STREAM_TYPE_DTSHD_MA;
  engine.OnSettingsChange(); pump(); consume(player, frame);
  player.m_audioSink.requested = T::STREAM_TYPE_DTSHD_CORE;
  engine.OnSettingsChange(); pump(); consume(player, frame);
  assert(player.m_passthroughStreamType == T::STREAM_TYPE_DTSHD_CORE);
  int destroys = player.m_audioSink.destroys;
  engine.OnSettingsChange(); pump(); consume(player, frame);
  assert(player.m_audioSink.destroys == destroys);

  // Off, unsupported/unavailable and fixed output all select decoded PCM.
  player.m_audioSink.requested = T::STREAM_TYPE_NULL;
  engine.OnSettingsChange(); pump(); consume(player, frame);
  assert(!player.m_pAudioCodec->NeedPassthrough());
  assert(player.m_audioClock == 123456);

  // Sync-to-display and realtime retain their passthrough prohibition.
  player.m_audioSink.requested = T::STREAM_TYPE_AC3;
  CServiceBroker::component.settings.sync = true;
  engine.OnSettingsChange(); pump(); consume(player, frame);
  assert(!player.m_pAudioCodec->NeedPassthrough());
  CServiceBroker::component.settings.sync = false;
  player.m_processInfo.realtime = true;
  engine.OnSettingsChange(); pump(); consume(player, frame);
  assert(!player.m_pAudioCodec->NeedPassthrough());
  player.m_processInfo.realtime = false;

  // A failed new decoder must leave the working path and buffers intact.
  CDVDFactoryCodec::fail = true;
  codec = player.m_pAudioCodec.get();
  destroys = player.m_audioSink.destroys;
  engine.OnSettingsChange(); pump(); consume(player, frame);
  assert(player.m_pAudioCodec.get() == codec && player.m_audioSink.destroys == destroys);
  CDVDFactoryCodec::fail = false;

  // Seek/queue flush must not lose a pending change.
  player.QueueAudioReconfigure();
  player.Flush(true);
  assert(player.m_messageQueue.messages.size() == 2 && player.m_audioSink.aborts == 1);
  consume(player, frame);
  assert(player.m_pAudioCodec->NeedPassthrough());
  player.QueueAudioReconfigure();
  player.FlushMessages();
  assert(player.m_messageQueue.messages.size() == 1);
  consume(player, frame);

  // Queue failure does not latch the coalescing flag permanently.
  player.m_messageQueue.fail = true;
  player.QueueAudioReconfigure();
  assert(!player.m_audioReconfigurePending);
  player.m_messageQueue.fail = false;
  player.QueueAudioReconfigure();
  consume(player, frame);

  // Delayed event jobs cannot invoke a player after it unsubscribes.
  engine.OnSettingsChange();
  player.OnExit();
  pump();
  assert(player.m_messageQueue.messages.empty());
  assert(!player.m_configurationAudioEngine);
  player.OnStartup();
  consume(player, frame);
  player.OnExit();
}
#else
int main()
{
  using T = CAEStreamInfo;
  auto& engine = CServiceBroker::engine;
  CVideoPlayerAudio player;
  player.OnStartup();
  engine.OnSettingsChange(); pump();
  assert(player.m_messageQueue.messages.empty());

  player.m_pAudioCodec = std::make_unique<CDVDAudioCodec>(true);
  player.m_passthroughStreamType = T::STREAM_TYPE_DTSHD_MA;
  player.m_audioSink.requested = T::STREAM_TYPE_DTSHD_CORE;
  auto* codec = player.m_pAudioCodec.get();
  assert(!player.SwitchCodecIfNeeded());
  assert(player.m_pAudioCodec.get() == codec);
  player.m_audioSink.requested = T::STREAM_TYPE_NULL;
  assert(player.SwitchCodecIfNeeded() && !player.m_pAudioCodec->NeedPassthrough());

  engine.m_settings.usesdtscorefallback = true;
  CServiceBroker::component.settings.coreFallback = false;
  assert(engine.UsesDtsCoreFallback());
  player.m_messageQueue.Put(std::make_shared<CDVDMsg>(CDVDMsg::GENERAL_FLUSH));
  player.FlushMessages();
  assert(player.m_messageQueue.messages.empty());
  player.OnExit();
}
#endif
"""

JOB_QUEUE = r"""
#pragma once
#include <functional>
#include <utility>
#include <vector>
struct CJob { static constexpr int PRIORITY_HIGH = 1; };
struct CJobQueue
{
  CJobQueue(bool, int, int) {}
  static inline std::vector<std::function<void()>> jobs;
  void Submit(std::function<void()> task) { jobs.push_back(std::move(task)); }
  static void Run()
  {
    auto pending = std::exchange(jobs, {});
    for (auto& task : pending) task();
  }
};
"""


def method(source, signature):
    start = source.index(signature)
    return source[start:source.index("\n}\n", start) + 3]


class AudioReconfigureTest(unittest.TestCase):
    def test_player_transitions(self):
        self.run_harness(ps5=True)

    def test_existing_non_ps5_behavior(self):
        self.run_harness(ps5=False)

    def run_harness(self, ps5):
        source = (ROOT / "xbmc/cores/VideoPlayer/VideoPlayerAudio.cpp").read_text()
        ae = (ROOT / "xbmc/cores/AudioEngine/Engines/ActiveAE/ActiveAE.cpp").read_text()
        functions = "\n".join(
            method(source, signature)
            for signature in (
                "void CVideoPlayerAudio::OnStartup()",
                "void CVideoPlayerAudio::OnExit()",
                "void CVideoPlayerAudio::QueueAudioReconfigure()",
                "void CVideoPlayerAudio::ReconfigureAudio(",
                "void CVideoPlayerAudio::Flush(bool",
                "void CVideoPlayerAudio::FlushMessages()",
                "bool CVideoPlayerAudio::SwitchCodecIfNeeded()",
            )
        )
        functions += method(ae, "void CActiveAE::OnSettingsChange()")
        functions += method(ae, "void CActiveAE::DeviceChange()")
        functions += method(ae, "bool CActiveAE::UsesDtsCoreFallback()")
        self.assertIn("ReconfigureAudio(audioframe);", source)
        self.assertIn("m_streamType", source)
        with tempfile.TemporaryDirectory(prefix="ps5-audio-reconfigure-") as directory:
            temp = Path(directory)
            for name, text in {
                "jobs/JobQueue.h": JOB_QUEUE,
                "threads/CriticalSection.h":
                    "#pragma once\n#include <mutex>\nusing CCriticalSection = std::recursive_mutex;\n",
                "harness.cpp": HARNESS.replace("FUNCTIONS", functions),
            }.items():
                path = temp / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            compiler = shutil.which("clang++") or shutil.which("g++")
            self.assertIsNotNone(compiler, "C++ compiler required")
            defines = ["-DMANAGED_AUDIO_TEST"] if ps5 else []
            result = subprocess.run(
                [compiler, "-std=c++20", *defines, "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-g",
                 "-I", str(temp), "-I", str(ROOT / "xbmc"), str(temp / "harness.cpp"),
                 "-o", str(temp / "harness")],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            subprocess.run([str(temp / "harness")], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
