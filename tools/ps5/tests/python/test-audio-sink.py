#!/usr/bin/env python3
"""Verify exact Sys PCM capability tuples rather than their Cartesian product."""
# SPDX-License-Identifier: GPL-2.0-or-later

import importlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import ps5_test_paths

ROOT = ps5_test_paths.ROOT
STUBS = importlib.import_module("test-audio-native-sink").STUBS
HARNESS = r"""
#include "platform/ps5/audio/AudioFormatPS5.h"
#include <cassert>
using namespace KODI::PLATFORM::PS5;
int main() {
 HdmiAudioCapabilities c;
 auto formats=GetPcmAudioFormatsPS5(c);
 assert(formats.size()==1 && formats[0].transport.mode==19 && formats[0].audioBits==16);
 c.valid=true;
 assert(GetPcmAudioFormatsPS5(c).empty()); // Valid negative data is not a detection failure.
 c.descriptors={{1,8,4,1},{1,2,64,5}};
 formats=GetPcmAudioFormatsPS5(c);
 for(const auto& f:formats) {
   assert(f.transport.sampleRate==48000 || f.transport.sampleRate==192000);
   if(f.transport.sampleRate==192000) assert(f.transport.outputChannels==2);
   if(f.transport.outputChannels>2) assert(f.audioBits==16 && f.transport.sampleRate==48000);
 }
 AEAudioFormat request; request.m_dataFormat=AE_FMT_FLOAT;
 request.m_sampleRate=48000; request.m_channelLayout=AE_CH_LAYOUT_7_1;
 auto selected=SelectPcmAudioFormatPS5(c,request);
 assert(selected && selected->transport.mode==23);
 request.m_sampleRate=192000;
 selected=SelectPcmAudioFormatPS5(c,request);
 assert(selected && selected->transport.mode==52 && selected->audioBits==24);
 c.descriptors={{1,8,0x7f,5}};
 formats=GetPcmAudioFormatsPS5(c); assert(formats.size()==36);
 for(const auto& f:formats) {
   assert(f.transport.sampleRate!=32000);
   assert(f.FrameBytes()==f.transport.outputChannels*f.transport.sampleBytes);
   assert(f.transport.channels==(f.transport.outputChannels==2?2:8));
   assert(f.transport.GrainBytes()<=32768);
   assert(f.dataFormat==(f.audioBits==16?AE_FMT_S16NE:AE_FMT_S24NE4MSB));
 }
 for(unsigned int rate:{44100,48000,88200,96000,176400,192000}) {
   request.m_sampleRate=rate;
   selected=SelectPcmAudioFormatPS5(c,request);
   assert(selected && selected->transport.sampleRate==rate);
 }
 c.descriptors={{1,6,4,5}};
 request.m_sampleRate=48000;
 selected=SelectPcmAudioFormatPS5(c,request);
 assert(selected && selected->transport.mode==22 && selected->Layout().Count()==6);
 assert(selected->FrameBytes()==24 && selected->transport.FrameBytes()==32);
 // Unsupported 20-bit-only records are not claimed as 24-bit support.
 c.descriptors={{1,8,4,2}};
 assert(GetPcmAudioFormatsPS5(c).empty());
}
"""


class PcmFormatTests(unittest.TestCase):
    def test_capability_intersection_rate_depth_layout_and_baseline(self):
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler)
        with tempfile.TemporaryDirectory(prefix="ps5-pcm-formats-") as temporary:
            path = Path(temporary)
            for name, content in STUBS.items():
                target = path / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
            (path / "formats.cpp").write_text(HARNESS)
            subprocess.run([compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                            "-I" + str(path), "-I" + str(ROOT / "xbmc"),
                            str(path / "formats.cpp"),
                            str(ROOT / "xbmc/cores/AudioEngine/Utils/AEChannelInfo.cpp"),
                            "-o", str(path / "formats")], check=True)
            subprocess.run([str(path / "formats")], check=True)


if __name__ == "__main__":
    unittest.main()
