#!/usr/bin/env python3
"""Exercise actual AE transcode selection and codec-switch reconfiguration."""
# SPDX-License-Identifier: GPL-2.0-or-later

import importlib
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest

import ps5_test_paths

ROOT = ps5_test_paths.ROOT

PLATFORM = r"""
#pragma once
#include "platform/ps5/audio/AudioCapabilitiesPS5.h"
using namespace KODI::PLATFORM::PS5;
struct CPlatformPS5 {
 std::array<AudioCodecPolicy,AUDIO_CODEC_COUNT> policies{};
 std::array<AudioCapability,AUDIO_CODEC_COUNT> detected{};
 std::array<NativeAudioSupport,AUDIO_CODEC_COUNT> native{};
 AudioPolicyDecision GetAudioPolicyDecision(AudioCodec codec,bool global,bool source) const {
   const auto i=static_cast<std::size_t>(codec);
   return EvaluateAudioPolicy(policies[i],detected[i],native[i],global,source);
 }
};
struct CServiceBroker {
 static CPlatformPS5& GetPlatform() { static CPlatformPS5 platform; return platform; }
};
"""

HARNESS = r"""
#include "ServiceBroker.h"
#include "cores/AudioEngine/Interfaces/AE.h"
#include "platform/ps5/audio/AudioFormatPS5.h"
#include "cores/AudioEngine/Utils/AEDeviceInfo.h"
#include "utils/log.h"
#include <cassert>
#include <chrono>
#include <string>
using namespace std::chrono_literals;
enum {MODE_PCM,MODE_RAW,MODE_TRANSCODE};
enum {AV_CODEC_ID_AC3,AV_CODEC_ID_EAC3};
inline unsigned int encoders=3;
const void* avcodec_find_encoder(int codec) {
 return encoders & (1u<<codec) ? &encoders : nullptr;
}
struct AudioSettings {
 int channels{AE_CH_LAYOUT_2_0},config{AE_CONFIG_AUTO};
 unsigned int samplerate{48000};
 bool passthrough{true},ac3transcode{true},stereoupmix{false};
 bool ac3passthrough{false},eac3passthrough{false};
 std::string device{"PS5:main"},passthroughdevice{"PS5:main"};
};
struct CActiveAE {
 AudioSettings m_settings;
 AEAudioFormat m_internalFormat,m_sinkRequestFormat,input;
 int m_mode{MODE_PCM};
 std::vector<int> m_streams{1};
 std::chrono::milliseconds m_extKeepConfig{0};
 struct {
   unsigned int codecs=3;
   bool managed=true;
   CAEDeviceInfo info;
   const CAEDeviceInfo* GetDeviceInfo(const std::string&) const {
     return managed ? &info : nullptr;
   }
   bool SupportsFormat(const std::string&,const AEAudioFormat& f) {
     return (codecs & (f.m_streamInfo.m_type==CAEStreamInfo::STREAM_TYPE_EAC3 ? 2 : 1)) &&
            (!managed || info.m_supportsRaw(f));
   }
   int GetDeviceType(const std::string&) { return -1; }
 } m_sink;
 struct {int GetWaterLevel() {return 0;}} m_stats;
 AEAudioFormat GetInputFormat() {return input;}
 bool SelectTranscodeFormat(const AudioSettings&,AEAudioFormat&);
 bool SupportsAudioConfigurationChanges() {return m_sink.managed;}
 void ApplySettingsToFormat(AEAudioFormat&,const AudioSettings&,int* = nullptr);
 bool NeedReconfigureBuffers();
 bool CompareFormat(const AEAudioFormat&,const AEAudioFormat&);
};
FUNCTIONS

int main() {
 CActiveAE engine;
 engine.m_sink.info.m_transcodeFormats={
   CAEStreamInfo::STREAM_TYPE_EAC3,CAEStreamInfo::STREAM_TYPE_AC3};
 engine.m_sink.info.m_supportsRaw=NATIVE_POLICY;
 auto& platform=CServiceBroker::GetPlatform();
 platform.native.fill(NativeAudioSupport::VERIFIED);
 constexpr auto ac3=static_cast<std::size_t>(AudioCodec::AC3);
 constexpr auto eac3=static_cast<std::size_t>(AudioCodec::EAC3);
 for(int acPolicy=0;acPolicy<3;++acPolicy)
 for(int ecPolicy=0;ecPolicy<3;++ecPolicy)
 for(int acDetected=0;acDetected<3;++acDetected)
 for(int ecDetected=0;ecDetected<3;++ecDetected)
 for(encoders=0;encoders<4;++encoders)
 for(engine.m_sink.codecs=0;engine.m_sink.codecs<4;++engine.m_sink.codecs)
 for(bool master:{false,true})
 for(bool fixed:{false,true}) {
   platform.policies[ac3]=static_cast<AudioCodecPolicy>(acPolicy);
   platform.policies[eac3]=static_cast<AudioCodecPolicy>(ecPolicy);
   platform.detected[ac3]=static_cast<AudioCapability>(acDetected);
   platform.detected[eac3]=static_cast<AudioCapability>(ecDetected);
   engine.m_settings.passthrough=master;
   engine.m_settings.config=fixed?AE_CONFIG_FIXED:AE_CONFIG_AUTO;
   const bool ac=master && !fixed && (encoders&1) && (engine.m_sink.codecs&1) &&
       (acPolicy==1 || (acPolicy==0 &&
        platform.detected[ac3]==AudioCapability::SUPPORTED));
   const bool ec=master && !fixed && (encoders&2) && (engine.m_sink.codecs&2) &&
       (ecPolicy==1 || (ecPolicy==0 &&
        platform.detected[eac3]==AudioCapability::SUPPORTED));
   AEAudioFormat target;
   assert(engine.SelectTranscodeFormat(engine.m_settings,target)==(ac||ec));
   AEAudioFormat source;
   source.m_dataFormat=AE_FMT_FLOAT;
   source.m_sampleRate=48000;
   source.m_channelLayout=AE_CH_LAYOUT_7_1;
   int mode=-1;
   engine.ApplySettingsToFormat(source,engine.m_settings,&mode);
   assert((mode==MODE_TRANSCODE)==(ac||ec));
   if(ac||ec) {
     const auto expected=ec?CAEStreamInfo::STREAM_TYPE_EAC3:CAEStreamInfo::STREAM_TYPE_AC3;
     assert(target.m_streamInfo.m_type==expected && source.m_streamInfo.m_type==expected);
     assert(source.m_dataFormat==AE_FMT_RAW && source.m_sampleRate==48000);
   }
 }
 encoders=engine.m_sink.codecs=3;
 platform.policies.fill(AudioCodecPolicy::FORCE_ON);
 engine.m_settings.passthrough=true;
 engine.m_settings.config=AE_CONFIG_AUTO;
 engine.input.m_dataFormat=AE_FMT_FLOAT;
 engine.input.m_channelLayout=AE_CH_LAYOUT_7_1;
 engine.input.m_sampleRate=48000;
 engine.m_sinkRequestFormat=engine.input;
 engine.ApplySettingsToFormat(engine.m_sinkRequestFormat,engine.m_settings);
 assert(!engine.NeedReconfigureBuffers());
 platform.policies[eac3]=AudioCodecPolicy::FORCE_OFF;
 assert(engine.NeedReconfigureBuffers());
 engine.m_sinkRequestFormat=engine.input;
 engine.ApplySettingsToFormat(engine.m_sinkRequestFormat,engine.m_settings);
 assert(engine.m_sinkRequestFormat.m_streamInfo.m_type==CAEStreamInfo::STREAM_TYPE_AC3);
 assert(!engine.NeedReconfigureBuffers());
 platform.policies[ac3]=AudioCodecPolicy::FORCE_OFF;
 assert(engine.NeedReconfigureBuffers());
 for(bool optedIn:{false,true})
 for(int channels:{int(AE_CH_LAYOUT_2_0),int(AE_CH_LAYOUT_7_1)})
 for(bool active:{false,true})
 for(bool multichannel:{false,true})
 for(bool upmix:{false,true}) {
   platform.policies.fill(AudioCodecPolicy::FORCE_ON);
   engine.m_settings.ac3transcode=optedIn;
   engine.m_settings.channels=channels;
   engine.m_settings.stereoupmix=upmix;
   engine.m_streams=active?std::vector<int>{1}:std::vector<int>{};
   auto source=engine.input;
   source.m_channelLayout=multichannel?AE_CH_LAYOUT_7_1:AE_CH_LAYOUT_2_0;
   int mode;
   engine.ApplySettingsToFormat(source,engine.m_settings,&mode);
   assert((mode==MODE_TRANSCODE)==
          (optedIn && channels==AE_CH_LAYOUT_2_0 && active && (multichannel||upmix)));
 }
 platform.native.fill(NativeAudioSupport::FAILED);
 AEAudioFormat target;
 assert(!engine.SelectTranscodeFormat(engine.m_settings,target));

 // Sinks without a managed format list retain the original AC3 gate and encoder fallback.
 engine.m_sink.managed=false;
 engine.m_settings.passthrough=true;
 engine.m_settings.config=AE_CONFIG_AUTO;
 engine.m_settings.ac3passthrough=false;
 assert(!engine.SelectTranscodeFormat(engine.m_settings,target));
 engine.m_settings.ac3passthrough=true;
 engine.m_settings.eac3passthrough=false;
 target.m_frameSize=123;
 target.m_frames=321;
 encoders=engine.m_sink.codecs=0;
 assert(engine.SelectTranscodeFormat(engine.m_settings,target));
 assert(target.m_streamInfo.m_type==CAEStreamInfo::STREAM_TYPE_AC3);
 assert(target.m_frameSize==123 && target.m_frames==321);
 engine.m_settings.eac3passthrough=true;
 engine.m_sink.codecs=2;
 assert(engine.SelectTranscodeFormat(engine.m_settings,target));
 assert(target.m_streamInfo.m_type==CAEStreamInfo::STREAM_TYPE_EAC3);
 assert(target.m_frameSize==123 && target.m_frames==321);
}
"""


class TranscodeTests(unittest.TestCase):
    def test_explicit_encoder_fallback_policy(self):
        source = (ROOT / "xbmc/cores/AudioEngine/Encoders/AEEncoderFFmpeg.cpp").read_text()
        header = (ROOT / "xbmc/cores/AudioEngine/Encoders/AEEncoderFFmpeg.h").read_text()
        declaration = re.search(r"explicit CAEEncoderFFmpeg\(.*?\);", header)
        constructor = re.search(r"CAEEncoderFFmpeg::CAEEncoderFFmpeg\(.*?\n\}", source, re.S)
        self.assertIsNotNone(declaration)
        self.assertIsNotNone(constructor)
        start = source.index("bool CAEEncoderFFmpeg::Initialize(")
        end = source.index("  m_CodecCtx = avcodec_alloc_context3(codec);", start)
        selection = source[start:end] + "  return true;\n}\n"
        harness = r"""
#include <cassert>
#include <string>
enum {AV_CODEC_ID_AC3, AV_CODEC_ID_EAC3, LOGERROR, LOGWARNING,
      AC3_ENCODE_BITRATE=640000, EAC3_ENCODE_BITRATE=384000};
struct AVCodec {};
unsigned int available=0, ac3Queries=0;
const AVCodec* avcodec_find_encoder(int codec) {
  if(codec==AV_CODEC_ID_AC3) ++ac3Queries;
  static AVCodec value;
  return available & (1u<<codec) ? &value : nullptr;
}
struct CLog { template<class... T> static void Log(T&&...) {} };
struct CAEStreamInfo { enum {STREAM_TYPE_AC3, STREAM_TYPE_EAC3}; int m_type; };
struct AEAudioFormat { CAEStreamInfo m_streamInfo; };
struct CAEEncoderFFmpeg {
  DECLARATION
  bool Initialize(AEAudioFormat&,bool);
  void Reset() {}
  const bool m_allowFallback;
  void* m_CodecCtx;
  std::string m_CodecName;
  int m_CodecID{}, m_BitRate{};
};
CONSTRUCTOR
SELECTION
int main() {
  for(available=0;available<4;++available)
    for(bool fallback:{false,true})
      for(int type:{CAEStreamInfo::STREAM_TYPE_AC3,CAEStreamInfo::STREAM_TYPE_EAC3}) {
        CAEEncoderFFmpeg encoder(fallback);
        AEAudioFormat format{{type}};
        ac3Queries=0;
        const bool changed=type==CAEStreamInfo::STREAM_TYPE_EAC3 && !(available&2) && fallback;
        const bool expected=type==CAEStreamInfo::STREAM_TYPE_AC3 ? available&1 :
                            (available&2) || (changed && (available&1));
        assert(encoder.Initialize(format,true)==expected);
        assert(format.m_streamInfo.m_type==(changed?CAEStreamInfo::STREAM_TYPE_AC3:type));
        if(!fallback && type==CAEStreamInfo::STREAM_TYPE_EAC3) assert(ac3Queries==0);
      }
  CAEEncoderFFmpeg legacy;
  assert(legacy.m_allowFallback);
}
""".replace("DECLARATION", declaration.group()).replace(
            "CONSTRUCTOR", constructor.group()).replace("SELECTION", selection)
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler)
        with tempfile.TemporaryDirectory(prefix="audio-encoder-policy-") as directory:
            path = Path(directory)
            program = path / "encoder-policy.cpp"
            program.write_text(harness)
            binary = path / "encoder-policy"
            subprocess.run([compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                            "-Wno-unused-parameter", "-fsanitize=address,undefined",
                            str(program), "-o", str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=15)

    def test_real_encoder_success_failure_and_no_implicit_ps5_fallback(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        flags = subprocess.run(
            ["pkg-config", "--cflags", "--libs", "libavcodec", "libavutil"],
            text=True, capture_output=True, check=True).stdout
        harness = r"""
#include "cores/AudioEngine/Encoders/AEEncoderFFmpeg.h"
#include <cassert>
#include <vector>
bool missingEac3=false,failOpen=false,failAllocation=false;
int ac3Queries=0;
extern "C" const AVCodec* __real_avcodec_find_encoder(AVCodecID);
extern "C" AVCodecContext* __real_avcodec_alloc_context3(const AVCodec*);
extern "C" int __real_avcodec_open2(AVCodecContext*,const AVCodec*,AVDictionary**);
extern "C" const AVCodec* __wrap_avcodec_find_encoder(AVCodecID codec) {
 if(codec==AV_CODEC_ID_AC3) ++ac3Queries;
 return codec==AV_CODEC_ID_EAC3 && missingEac3?nullptr:__real_avcodec_find_encoder(codec);
}
extern "C" AVCodecContext* __wrap_avcodec_alloc_context3(const AVCodec* codec) {
 return failAllocation?nullptr:__real_avcodec_alloc_context3(codec);
}
extern "C" int __wrap_avcodec_open2(AVCodecContext* context,const AVCodec* codec,
                                   AVDictionary** options) {
 return failOpen?AVERROR(EINVAL):__real_avcodec_open2(context,codec,options);
}
AEAudioFormat Request(CAEStreamInfo::DataType codec) {
 AEAudioFormat format;
 format.m_dataFormat=AE_FMT_FLOATP;
 format.m_sampleRate=48000;
 format.m_channelLayout=AE_CH_LAYOUT_5_1;
 format.m_streamInfo.m_type=codec;
 return format;
}
int main() {
 using T=CAEStreamInfo;
 for(auto codec:{T::STREAM_TYPE_AC3,T::STREAM_TYPE_EAC3}) {
   CAEEncoderFFmpeg encoder(false);
   auto format=Request(codec);
   assert(encoder.Initialize(format,true));
   assert(format.m_streamInfo.m_type==codec);
   assert(encoder.GetCodecID()==(codec==T::STREAM_TYPE_AC3?AV_CODEC_ID_AC3:AV_CODEC_ID_EAC3));
   assert(encoder.IsCompatible(format));
   auto other=format;
   other.m_streamInfo.m_type=codec==T::STREAM_TYPE_AC3?T::STREAM_TYPE_EAC3:T::STREAM_TYPE_AC3;
   assert(!encoder.IsCompatible(other));
   assert(format.m_frames>0 && format.m_frameSize>0);
   std::vector<uint8_t> input(format.m_frames*format.m_frameSize),output(16384);
   const auto encoded=encoder.Encode(input.data(),input.size(),output.data(),output.size());
   assert(encoded>0 && output[0]==0x0b && output[1]==0x77);
 }
 missingEac3=true;
 ac3Queries=0;
 {
#ifdef TARGET_PS5
   CAEEncoderFFmpeg encoder(false);
#else
   CAEEncoderFFmpeg encoder;
#endif
   auto format=Request(T::STREAM_TYPE_EAC3);
#ifdef TARGET_PS5
   assert(!encoder.Initialize(format,true));
   assert(format.m_streamInfo.m_type==T::STREAM_TYPE_EAC3 && ac3Queries==0);
#else
   assert(encoder.Initialize(format,true));
   assert(format.m_streamInfo.m_type==T::STREAM_TYPE_AC3 && ac3Queries==1);
#endif
 }
 missingEac3=false;
 for(bool allocation:{false,true}) {
   failAllocation=allocation;
   failOpen=!allocation;
   for(auto codec:{T::STREAM_TYPE_AC3,T::STREAM_TYPE_EAC3}) {
     CAEEncoderFFmpeg encoder;
     auto format=Request(codec);
     assert(!encoder.Initialize(format,true));
     assert(format.m_streamInfo.m_type==codec);
   }
 }
}
"""
        with tempfile.TemporaryDirectory(prefix="ps5-encoder-") as directory:
            path = Path(directory)
            fixtures = {
                "cores/FFmpeg.h": r"""#pragma once
#include <stdexcept>
#include <string>
namespace FFMPEG_HELP_TOOLS {
inline std::string FFMpegErrorToString(int error) {return std::to_string(error);}
struct FFMpegException:std::runtime_error {
 template<class... T> FFMpegException(const char* message,T&&...):std::runtime_error(message) {}
};
}
""",
                "cores/AudioEngine/Utils/AEUtil.h": r"""#pragma once
#include "cores/AudioEngine/Utils/AEAudioFormat.h"
struct CAEUtil {
 static unsigned int DataFormatToBits(AEDataFormat format) {
   switch(format) {
     case AE_FMT_DOUBLE:return 64;
     case AE_FMT_S16NE:return 16;
     case AE_FMT_U8:return 8;
     default:return 32;
   }
 }
};
""",
                "utils/log.h": r"""#pragma once
enum {LOGERROR,LOGWARNING,LOGINFO};
struct CLog {
 template<class... T> static void Log(int,const char*,T&&...) {}
 template<class... T> static void LogF(int,const char*,T&&...) {}
};
""",
                "encoder.cpp": harness,
            }
            for name, text in fixtures.items():
                target = path / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            for ps5 in (False, True):
                output = path / ("encoder-ps5" if ps5 else "encoder-generic")
                subprocess.run(
                    [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                     "-fsanitize=address,undefined", "-g", *(["-DTARGET_PS5"] if ps5 else []),
                     "-I" + str(path), "-I" + str(ROOT / "xbmc"), str(path / "encoder.cpp"),
                     str(ROOT / "xbmc/cores/AudioEngine/Encoders/AEEncoderFFmpeg.cpp"),
                     str(ROOT / "xbmc/cores/AudioEngine/Utils/AEChannelInfo.cpp"),
                     "-Wl,--wrap=avcodec_find_encoder,--wrap=avcodec_open2,--wrap=avcodec_alloc_context3",
                     *shlex.split(flags), "-o", str(output)], check=True)
                subprocess.run([str(output)], check=True, timeout=30)

    def test_effective_policy_encoder_sink_matrix_and_codec_switch(self):
        source = (ROOT / "xbmc/cores/AudioEngine/Engines/ActiveAE/ActiveAE.cpp").read_text()
        functions = []
        for signature in ("bool CActiveAE::SelectTranscodeFormat(",
                          "void CActiveAE::ApplySettingsToFormat(",
                          "bool CActiveAE::NeedReconfigureBuffers()",
                          "bool CActiveAE::CompareFormat("):
            start = source.index(signature)
            functions.append(source[start:source.index("\n}\n", start) + 3])
        interface = (ROOT / "xbmc/cores/AudioEngine/Interfaces/AE.h").read_text()
        macros = re.findall(r"^#define AE_CONFIG_.*", interface, re.M)
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        sink = (ROOT / "xbmc/platform/ps5/audio/AESinkPS5.cpp").read_text()
        policy = re.search(r"info\.m_supportsRaw = (\[\].*?\n  \});", sink, re.S)
        self.assertIsNotNone(policy)
        with tempfile.TemporaryDirectory(prefix="ps5-transcode-") as directory:
            path = Path(directory)
            fixtures = {
                "ServiceBroker.h": PLATFORM,
                "cores/AudioEngine/Interfaces/AE.h": "#pragma once\n" + "\n".join(macros),
                "utils/log.h": importlib.import_module("test-audio-native-sink").LOG,
                "transcode.cpp": HARNESS.replace("FUNCTIONS", "\n".join(functions)).replace(
                    "NATIVE_POLICY", policy.group(1)),
            }
            for name, text in fixtures.items():
                target = path / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            for ps5 in (False, True):
                output = path / ("transcode-ps5" if ps5 else "transcode-generic")
                subprocess.run(
                    [compiler, "-std=c++20", *(["-DTARGET_PS5"] if ps5 else []),
                     "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-g",
                     "-I" + str(path), "-I" + str(ROOT / "xbmc"), str(path / "transcode.cpp"),
                     str(ROOT / "xbmc/platform/ps5/audio/AudioCapabilitiesPS5.cpp"),
                     str(ROOT / "xbmc/cores/AudioEngine/Utils/AEChannelInfo.cpp"),
                     "-o", str(output)], check=True)
                subprocess.run([str(output)], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
