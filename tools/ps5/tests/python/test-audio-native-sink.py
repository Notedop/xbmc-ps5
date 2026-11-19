#!/usr/bin/env python3
"""Actual-source unified PS5 sink, IEC routing, PCM packing and failure tests."""
# SPDX-License-Identifier: GPL-2.0-or-later

import importlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import ps5_test_paths

ROOT = ps5_test_paths.ROOT
LOG = importlib.import_module("test-audio-monitor").LOG
STUBS = {
    "libavutil/crc.h": "#pragma once\n#include <stdint.h>\ntypedef uint32_t AVCRC;\n",
    "cores/AudioEngine/Interfaces/AE.h": """
#pragma once
#include "cores/AudioEngine/Utils/AEAudioFormat.h"
#define AE_CONFIG_FIXED 1
""",
    "cores/AudioEngine/Utils/AEUtil.h": """
#pragma once
struct AEDelayStatus { double delay{}; void SetDelay(double value) { delay = value; } };
""",
    "cores/AudioEngine/AESinkFactory.h": """
#pragma once
#include "cores/AudioEngine/Interfaces/AESink.h"
#include "cores/AudioEngine/Utils/AEDeviceInfo.h"
#include <map>
#include <memory>
namespace AE {
struct AESinkDevice { std::string driver, name, friendlyName; };
struct AESinkInfo { std::string m_sinkName; AEDeviceInfoList m_deviceInfoList; };
struct AESinkRegEntry {
 std::string sinkName;
 std::unique_ptr<IAESink> (*createFunc)(std::string&, AEAudioFormat&);
 void (*enumerateFunc)(AEDeviceInfoList&, bool);
};
struct CAESinkFactory {
 inline static AESinkRegEntry registered{};
 inline static std::map<std::string, AESinkRegEntry> m_AESinkRegEntry;
 static void RegisterSink(const AESinkRegEntry& entry) {
   registered = entry; m_AESinkRegEntry[entry.sinkName] = entry;
 }
 static AESinkDevice ParseDevice(const std::string&);
};
}
""",
    "settings/Settings.h": """
#pragma once
inline bool globalPassthrough = true, fixed = false;
struct CSettings {
 static constexpr int SETTING_AUDIOOUTPUT_PASSTHROUGH = 1, SETTING_AUDIOOUTPUT_CONFIG = 2;
 bool GetBool(int) const { return globalPassthrough; }
 int GetInt(int) const { return fixed ? 1 : 2; }
};
""",
    "settings/SettingsComponent.h": """
#pragma once
#include "settings/Settings.h"
#include <memory>
struct CSettingsComponent {
 std::shared_ptr<CSettings> GetSettings() const { return std::make_shared<CSettings>(); }
};
""",
    "platform/ps5/PlatformPS5.h": """
#pragma once
#include "platform/ps5/audio/AudioCapabilitiesPS5.h"
inline bool policyAllowed = true, debugLogging = false;
inline KODI::PLATFORM::PS5::HdmiAudioCapabilities capabilities;
inline unsigned int fatal = 0;
struct CPlatformPS5 {
 KODI::PLATFORM::PS5::HdmiAudioCapabilities GetAudioCapabilities() const { return capabilities; }
 KODI::PLATFORM::PS5::AudioPolicyDecision GetAudioPolicyDecision(
     KODI::PLATFORM::PS5::AudioCodec, bool global, bool source) const {
   return {policyAllowed && global && source};
 }
};
""",
    "ServiceBroker.h": """
#pragma once
#include "platform/ps5/PlatformPS5.h"
#include "settings/SettingsComponent.h"
struct CServiceBroker {
 static auto GetSettingsComponent() { return std::make_shared<CSettingsComponent>(); }
 static CPlatformPS5& GetPlatform() { static CPlatformPS5 platform; return platform; }
 struct Logging { bool IsLogLevelLogged(int) const { return debugLogging; } };
 static Logging& GetLogging() { static Logging logging; return logging; }
};
""",
}

HARNESS = r"""
#include "platform/ps5/audio/AESinkPS5.h"
#include "platform/ps5/audio/AudioMonitorPS5.h"
#include "cores/AudioEngine/AESinkFactory.h"
#include "cores/AudioEngine/Utils/AEBitstreamPacker.h"
#include "ServiceBroker.h"
#include <algorithm>
#include <cassert>
#include <cctype>
#include <climits>
#include <sstream>
#include <vector>
using namespace KODI::PLATFORM::PS5;
using namespace AE;
struct StringUtils {
 static bool EqualsNoCase(const std::string& a, const std::string& b) {
   return a.size() == b.size() && std::equal(a.begin(), a.end(), b.begin(),
       [](unsigned char x, unsigned char y) { return std::tolower(x) == std::tolower(y); });
 }
};
using AEDeviceList = std::vector<std::pair<std::string, std::string>>;
struct CActiveAESink {
 std::vector<AESinkInfo> m_sinkInfoList;
 void EnumerateSinkList(bool, const std::string&) {}
 void EnumerateOutputDevices(AEDeviceList&, bool);
 std::string ValidateOuputDevice(const std::string&, bool) const;
 bool HasPassthroughDevice();
 const CAEDeviceInfo* GetDeviceInfo(const std::string&) const;
 bool SupportsFormat(const std::string&, AEAudioFormat&);
};
DEVICE_ROUTING
unsigned int expectedMode = 19, grainBytes = 1024, calls = 0, outputs = 0, failAt = 0;
std::vector<uint8_t> output;
std::vector<std::string> phases;
int32_t KODI::PLATFORM::PS5::InitializeAudioOutPS5() { phases.push_back("init"); return 0; }
extern "C" int32_t sceAudioOutSysOpen(int32_t user, uint32_t mode) {
 assert(user == 0xff && mode == expectedMode); ++calls; phases.push_back("open");
 grainBytes = GetNativeAudioStreamFormatPS5(mode)->GrainBytes(); return 42;
}
extern "C" int32_t sceAudioOutSysConfigureOutput(int32_t selector, uint32_t flags,
 uint32_t mode, uint8_t policy, void* aux) {
 assert(selector == 1 && flags == 0 && (mode == expectedMode || mode == 0xff) &&
        policy == 0xff && !aux);
 ++calls; phases.push_back(mode == 0xff ? "reset" : "configure"); return 0;
}
extern "C" int32_t sceAudioOutSysClose(int32_t handle) {
 assert(handle == 42); ++calls; phases.push_back("close"); return 0;
}
extern "C" int32_t sceAudioOutOutput(int32_t handle, const void* data) {
 assert(handle == 42); ++calls;
 if (data) {
   if (++outputs == failAt) return -1;
   const auto* bytes = static_cast<const uint8_t*>(data);
   output.insert(output.end(), bytes, bytes + grainBytes);
 }
 return 0x100;
}
AEAudioFormat Raw(CAEStreamInfo::DataType type, unsigned int rate = 48000) {
 AEAudioFormat f;
 f.m_dataFormat = AE_FMT_RAW; f.m_streamInfo = CAEStreamInfo{};
 f.m_streamInfo.m_type = type; f.m_streamInfo.m_sampleRate = rate;
 f.m_streamInfo.m_dtsPeriod = type == CAEStreamInfo::STREAM_TYPE_DTSHD_MA ? 8192 : 2048;
 f.m_sampleRate = CAEBitstreamPacker::GetOutputRate(f.m_streamInfo);
 f.m_channelLayout = CAEBitstreamPacker::GetOutputChannelMap(f.m_streamInfo);
 return f;
}
int main(int argc, char** argv) {
 assert(argc == 2);
 std::string device = "main", scenario = argv[1];
 if (scenario.starts_with("failure")) {
   CAESinkPS5 sink;
   AEAudioFormat format;
   format.m_dataFormat = AE_FMT_S16NE; format.m_sampleRate = 48000;
   format.m_channelLayout = AE_CH_LAYOUT_2_0;
   assert(sink.Initialize(format, device));
   std::vector<uint8_t> bytes(2 * 256 * 4, 0x5a); auto* pointer = bytes.data();
   failAt = scenario == "failure-first" ? 1 : 2;
   assert(sink.AddPackets(&pointer, 512, 0) == INT_MAX && fatal == 1);
   const auto before = calls;
   assert(sink.AddPackets(&pointer, 256, 0) == INT_MAX);
   sink.Flush(); sink.Drain(); sink.Deinitialize();
   assert(calls == before && fatal == 1); return 0;
 }
 capabilities.valid = true; capabilities.descriptors = {{1, 8, 0x7e, 5}};
 CAESinkPS5::Register(); assert(CAESinkFactory::registered.createFunc == CAESinkPS5::Create);
 AEDeviceInfoList devices; CAESinkPS5::EnumerateDevicesEx(devices, true);
 assert(devices.size() == 1 && devices[0].m_deviceName == "main");
 assert(!devices[0].m_onlyPCM && !devices[0].m_onlyPassthrough);
 assert(devices[0].m_wantsIECPassthrough && devices[0].m_streamTypes.size() == 9);
 assert(devices[0].m_supportsAudioConfigurationChanges);
 assert(devices[0].m_transcodeSetting == "audiooutput.ps5transcode");
 assert(devices[0].m_transcodeFormats == (AEDataTypeList{
   CAEStreamInfo::STREAM_TYPE_EAC3, CAEStreamInfo::STREAM_TYPE_AC3}));
 assert(devices[0].m_sampleRates == (AESampleRateList{44100,48000,88200,96000,176400,192000}));
 CActiveAESink routing; routing.m_sinkInfoList.push_back({"PS5", devices});
 AEDeviceList pcmDevices, rawDevices;
 routing.EnumerateOutputDevices(pcmDevices, false); routing.EnumerateOutputDevices(rawDevices, true);
 assert(pcmDevices.size() == 1 && rawDevices.size() == 1);
 assert(pcmDevices[0].second == rawDevices[0].second && routing.HasPassthroughDevice());
 assert(routing.ValidateOuputDevice(pcmDevices[0].second, false) == pcmDevices[0].second);
 assert(routing.ValidateOuputDevice(pcmDevices[0].second, true) == pcmDevices[0].second);
 assert(routing.GetDeviceInfo("PS5:main"));
 assert(!routing.GetDeviceInfo("PS5:missing") && !routing.GetDeviceInfo("other:main"));
 for (auto type : {CAEStreamInfo::STREAM_TYPE_DTSHD, CAEStreamInfo::STREAM_TYPE_DTSHD_MA}) {
   auto query = Raw(type);
   query.m_streamInfo.m_dtsPeriod = 0;
   query.m_streamInfo.m_frameSize = 0;
   assert(routing.SupportsFormat("PS5:main", query));
   const auto before = calls;
   assert(!CAESinkPS5::Create(device, query) && calls == before);
   query.m_streamInfo.m_frameSize = 1000;
   assert(!routing.SupportsFormat("PS5:main", query));
   assert(!CAESinkPS5::Create(device, query) && calls == before);
 }
 for (auto type : {CAEStreamInfo::STREAM_TYPE_AC3, CAEStreamInfo::STREAM_TYPE_EAC3,
      CAEStreamInfo::STREAM_TYPE_DTS_512, CAEStreamInfo::STREAM_TYPE_DTS_1024,
      CAEStreamInfo::STREAM_TYPE_DTS_2048, CAEStreamInfo::STREAM_TYPE_DTSHD_CORE,
      CAEStreamInfo::STREAM_TYPE_TRUEHD, CAEStreamInfo::STREAM_TYPE_DTSHD,
      CAEStreamInfo::STREAM_TYPE_DTSHD_MA}) {
   for (unsigned int rate : {0,32000,44100,48000,88200,96000,176400,192000}) {
     auto format = Raw(type, rate);
     auto selected = SelectNativeAudioStreamPS5(format.m_streamInfo);
     const bool valid = rate == 48000 ||
       (type == CAEStreamInfo::STREAM_TYPE_TRUEHD && (rate == 96000 || rate == 192000));
     assert(bool(selected) == valid);
     assert(routing.SupportsFormat("PS5:main", format) == (valid || rate == 0));
     policyAllowed = false;
     assert(!routing.SupportsFormat("PS5:main", format));
     policyAllowed = true;
     const auto before = calls;
     if (selected) expectedMode = selected->carrier.mode;
     output.clear();
     auto sink = CAESinkPS5::Create(device, format);
     assert(bool(sink) == valid);
     if (!sink) { assert(calls == before); continue; }
     assert(dynamic_cast<CAESinkPS5*>(sink.get()));
     assert(format.m_dataFormat == AE_FMT_S16NE && format.m_frames == selected->carrier.grainFrames);
     const auto grain = selected->carrier.GrainBytes();
     assert(output.size() == 75 * grain);
     for (unsigned int pos = 0; pos < output.size(); pos += grain)
       assert(output[pos] == 0x72 && output[pos+1] == 0xf8 &&
              output[pos+2] == 0x1f && output[pos+3] == 0x4e);
     CAEBitstreamPacker packer;
     std::vector<uint8_t> elementary(type == CAEStreamInfo::STREAM_TYPE_TRUEHD ? 61424 : 256,0x5a);
     elementary[0] = 0x0b; elementary[1] = 0x77; format.m_streamInfo.m_repeat = 1;
     packer.Pack(format.m_streamInfo,elementary.data(),elementary.size());
     assert(packer.GetSize() > 0);
     auto* packet = packer.GetBuffer(); output.clear();
     const auto frames = packer.GetSize()/format.m_frameSize;
     assert(sink->AddPackets(&packet,frames,0) == frames);
     sink->Drain();
     assert(std::equal(packet,packet+packer.GetSize(),output.begin()));
     const auto padded = (packer.GetSize()+grain-1)/grain*grain;
     assert(output.size() == padded + 100*grain);
     const auto drained = output.size(); sink->Drain(); assert(output.size() == drained);
     sink->Flush(); assert(output.size() == drained + 75*grain);
   }
 }
 for (auto type : {CAEStreamInfo::STREAM_TYPE_DTSHD,CAEStreamInfo::STREAM_TYPE_DTSHD_MA})
   for (unsigned int period : {0,511,512,1024,2048,4096,8192,16384,16385,32768}) {
     auto format = Raw(type); format.m_streamInfo.m_dtsPeriod = period;
     format.m_streamInfo.m_frameSize = 1000;
     const bool valid = period >= 512 && period <= 16384 && !(period & (period-1));
     assert(bool(SelectNativeAudioStreamPS5(format.m_streamInfo)) == valid);
     assert(routing.SupportsFormat("PS5:main", format) == valid);
     if (valid) {
       format.m_streamInfo.m_frameSize = period*4-20;
       assert(SelectNativeAudioStreamPS5(format.m_streamInfo));
       ++format.m_streamInfo.m_frameSize; assert(!SelectNativeAudioStreamPS5(format.m_streamInfo));
     }
   }
 for (unsigned int channels : {2,6,8})
   for (auto width : {AE_FMT_S16NE,AE_FMT_S24NE4MSB})
     for (unsigned int rate : {44100,48000,88200,96000,176400,192000}) {
       AEAudioFormat f; f.m_dataFormat=width; f.m_sampleRate=rate;
       f.m_channelLayout=channels==2?AE_CH_LAYOUT_2_0:channels==6?AE_CH_LAYOUT_5_1:AE_CH_LAYOUT_7_1;
       auto selected=SelectPcmAudioFormatPS5(capabilities,f); assert(selected);
       expectedMode=selected->transport.mode; output.clear();
       // PCM must remain available with both compressed gates closed.
       globalPassthrough=false; fixed=true; policyAllowed=false;
       auto sink=CAESinkPS5::Create(device,f); assert(sink && output.empty());
       assert(f.m_sampleRate==rate && f.m_channelLayout.Count()==channels);
       assert(f.m_dataFormat==width && f.m_frameSize==channels*(width==AE_FMT_S16NE?2:4));
       std::vector<uint8_t> samples((f.m_frames+8)*f.m_frameSize);
       for (unsigned int i=0;i<samples.size();++i) samples[i]=i%251+1;
       auto* pointer=samples.data();
       assert(sink->AddPackets(&pointer,7,1)==7 && output.empty());
       assert(sink->AddPackets(&pointer,f.m_frames-7,8)==f.m_frames-7);
       assert(output.size()==selected->transport.GrainBytes());
       for (unsigned int frame=0;frame<f.m_frames;++frame) {
         const auto dst=frame*selected->transport.FrameBytes();
         assert(std::equal(samples.begin()+(frame+1)*f.m_frameSize,
                           samples.begin()+(frame+2)*f.m_frameSize,output.begin()+dst));
         assert(std::all_of(output.begin()+dst+f.m_frameSize,
                            output.begin()+dst+selected->transport.FrameBytes(),
                            [](uint8_t b){return b==0;}));
       }
       assert(sink->AddPackets(&pointer,3,0)==3);
       sink->Flush(); const auto before=output.size(); sink->Drain(); assert(output.size()==before);
       assert(sink->AddPackets(&pointer,3,1)==3); sink->Drain();
       assert(output.size()==before+4*selected->transport.GrainBytes());
       assert(std::all_of(output.begin()+before+3*selected->transport.FrameBytes(),
                          output.end(),[](uint8_t b){return b==0;}));
     }
 for (int blocked=0;blocked<3;++blocked) {
   globalPassthrough=blocked!=0; fixed=blocked==1; policyAllowed=blocked!=2;
   auto f=Raw(CAEStreamInfo::STREAM_TYPE_AC3); const auto before=calls;
   assert(!CAESinkPS5::Create(device,f) && before==calls);
 }
 assert(fatal==0);
}
"""


def routing_methods():
    methods = []
    for filename, names in (
        ("xbmc/cores/AudioEngine/AESinkFactory.cpp", ("CAESinkFactory::ParseDevice",)),
        ("xbmc/cores/AudioEngine/Utils/AEDeviceInfo.cpp",
         ("CAEDeviceInfo::GetFriendlyName", "CAEDeviceInfo::ToDeviceString")),
        ("xbmc/cores/AudioEngine/Engines/ActiveAE/ActiveAESink.cpp",
         ("CActiveAESink::EnumerateOutputDevices", "CActiveAESink::ValidateOuputDevice",
          "CActiveAESink::HasPassthroughDevice", "CActiveAESink::GetDeviceInfo",
          "CActiveAESink::SupportsFormat")),
    ):
        text = (ROOT / filename).read_text()
        for name in names:
            method = re.search(r"(?:AESinkDevice|std::string|void|bool|const CAEDeviceInfo\*) " +
                               re.escape(name) + r"\(.*?\n\}", text, re.S)
            if not method:
                raise AssertionError(name)
            methods.append(method.group())
    return "\n".join(methods)


class NativeAudioSinkTests(unittest.TestCase):
    def test_unified_pcm_iec_routing_lifecycle_and_failures(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler)
        audio = ROOT / "xbmc/platform/ps5/audio"
        with tempfile.TemporaryDirectory(prefix="ps5-unified-audio-") as temporary:
            path = Path(temporary)
            for name, content in {**STUBS, "utils/log.h": LOG}.items():
                target = path / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
            (path / "sink.cpp").write_text(HARNESS.replace("DEVICE_ROUTING", routing_methods()))
            source = (audio / "AESinkPS5.cpp").read_text()
            self.assertIn("std::_Exit(EXIT_FAILURE)", source)
            # Only replace process termination to observe fail-closed behavior after injection.
            (path / "AESinkPS5.cpp").write_text(source.replace("std::_Exit(EXIT_FAILURE)", "++fatal"))
            binary = path / "sink"
            subprocess.run(
                [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                 "-Wno-unused-parameter", "-pthread", "-fsanitize=address,undefined", "-g",
                 "-I" + str(path), "-I" + str(ROOT / "xbmc"), "-I" + str(audio),
                 str(path / "sink.cpp"), str(path / "AESinkPS5.cpp"),
                 str(audio / "AudioNativeStreamPS5.cpp"),
                 *(str(ROOT / "xbmc/cores/AudioEngine/Utils" / name) for name in
                   ("AEChannelInfo.cpp", "AEBitstreamPacker.cpp", "AEPackIEC61937.cpp")),
                 "-o", str(binary)], check=True)
            for scenario in ("normal", "failure-first", "failure-last"):
                with self.subTest(scenario=scenario):
                    subprocess.run([str(binary), scenario], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
