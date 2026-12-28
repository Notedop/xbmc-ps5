#!/usr/bin/env python3
"""Exercise shared demux/PCM channel ordering with real host FFmpeg libraries."""
# SPDX-License-Identifier: GPL-2.0-or-later

import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import ps5_test_paths

ROOT = ps5_test_paths.ROOT
PLAYER = ROOT / "xbmc/cores/VideoPlayer"


def method(source, signature):
    start = source.index(signature)
    return source[start:source.index("\n}", start) + 2]


class AudioChannelLayoutTests(unittest.TestCase):
    def test_custom_layout_survives_demux_decode_and_native_layout_switch(self):
        codec = (PLAYER / "DVDCodecs/Audio/DVDAudioCodecFFmpeg.cpp").read_text()
        demux = (PLAYER / "DVDDemuxers/DVDDemuxFFmpeg.cpp").read_text()
        utility = (ROOT / "xbmc/cores/AudioEngine/Utils/AEUtil.cpp").read_text()
        capture = demux[demux.index("        const auto& channelLayout ="):
                        demux.index("        st->iSampleRate =", demux.index(
                            "        const auto& channelLayout ="))]
        start = codec.index("  av_channel_layout_uninit(&m_pCodecContext->ch_layout);")
        configure = codec[start:codec.index("  m_pCodecContext->sample_rate =", start)]
        harness = r"""
#include "cores/AudioEngine/Utils/AEChannelInfo.h"
extern "C" {
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
}
#include <array>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <memory>
#include <utility>
enum { LOGERROR, LOGINFO };
struct CLog {
  template<class... T> static void Log(int, const char*, T&&...) {}
};
struct Stream {
  int iChannels{};
  uint64_t iChannelLayout{};
  std::shared_ptr<const AVChannelLayout> m_channelLayout;
};
struct CDVDStreamInfo {
  int channels{};
  uint64_t channellayout{};
  std::shared_ptr<const AVChannelLayout> channelLayout;
};
std::unique_ptr<Stream> Capture(AVStream* pStream)
{
  auto* st = new Stream;
CAPTURE
  return std::unique_ptr<Stream>(st);
}
struct CAEUtil {
  static CAEChannelInfo GetAEChannelLayout(uint64_t);
};
MAPPING
struct CDVDAudioCodecFFmpeg {
  AVCodecContext* m_pCodecContext{};
  int m_channels{};
  uint64_t m_layout{}, m_hint_layout{};
  CAEChannelInfo m_channelLayout;
  ~CDVDAudioCodecFFmpeg() { Dispose(); }
  void Dispose() { avcodec_free_context(&m_pCodecContext); }
  bool Configure(const CDVDStreamInfo& hints) {
CONFIGURE
    return true;
  }
  void BuildChannelMap();
};
COUNT_BITS
BUILD_MAP

void Check(const char* layout, const std::array<AEChannel, 8>& expected, int channels)
{
  auto* format = avformat_alloc_context();
  auto* stream = avformat_new_stream(format, nullptr);
  assert(stream);
  assert(av_channel_layout_from_string(&stream->codecpar->ch_layout, layout) == 0);
  auto captured = Capture(stream);
  assert(captured && captured->iChannels == channels);
  CDVDStreamInfo hints{captured->iChannels, captured->iChannelLayout,
                      captured->m_channelLayout};
  captured.reset();
  avformat_free_context(format);
  for (auto id : {AV_CODEC_ID_PCM_S16LE, AV_CODEC_ID_PCM_S24LE,
                  AV_CODEC_ID_PCM_S32LE, AV_CODEC_ID_PCM_F32LE})
  {
    const AVCodec* decoder = avcodec_find_decoder(id);
    assert(decoder);
    CDVDAudioCodecFFmpeg codec;
    codec.m_pCodecContext = avcodec_alloc_context3(decoder);
    assert(codec.Configure(hints));
    codec.m_pCodecContext->sample_rate = 48000;
    assert(avcodec_open2(codec.m_pCodecContext, decoder, nullptr) == 0);
    codec.BuildChannelMap();
    assert(codec.m_channelLayout.Count() == static_cast<unsigned>(channels));
    for (int i = 0; i < channels; ++i)
      assert(codec.m_channelLayout[i] == expected[i]);
    AVPacket* packet = av_packet_alloc();
    int bytes = av_get_bits_per_sample(id) / 8;
    assert(av_new_packet(packet, channels * bytes * 32) == 0);
    std::memset(packet->data, 0, packet->size);
    assert(avcodec_send_packet(codec.m_pCodecContext, packet) == 0);
    AVFrame* frame = av_frame_alloc();
    assert(avcodec_receive_frame(codec.m_pCodecContext, frame) == 0);
    assert(frame->nb_samples == 32);
    assert(av_channel_layout_compare(&frame->ch_layout,
                                     &codec.m_pCodecContext->ch_layout) == 0);
    av_frame_free(&frame);
    av_packet_free(&packet);
    // Both same-count custom changes and returning to native order must refresh the map.
    av_channel_layout_uninit(&codec.m_pCodecContext->ch_layout);
    assert(av_channel_layout_from_string(&codec.m_pCodecContext->ch_layout,
                                        "8 channels (FR+FL+FC+LFE+SL+SR+BL+BR)") == 0);
    codec.BuildChannelMap();
    assert(codec.m_channelLayout[0] == AE_CH_FR);
    assert(codec.m_channelLayout[1] == AE_CH_FL);
    av_channel_layout_uninit(&codec.m_pCodecContext->ch_layout);
    av_channel_layout_default(&codec.m_pCodecContext->ch_layout, 8);
    codec.BuildChannelMap();
    assert(codec.m_channelLayout[4] == AE_CH_BL);
    assert(codec.m_channelLayout[6] == AE_CH_SL);
  }
}

int main()
{
  Check("8 channels (FL+FR+FC+LFE+SL+SR+BL+BR)",
        {AE_CH_FL, AE_CH_FR, AE_CH_FC, AE_CH_LFE, AE_CH_SL, AE_CH_SR, AE_CH_BL, AE_CH_BR}, 8);
  Check("7.1",
        {AE_CH_FL, AE_CH_FR, AE_CH_FC, AE_CH_LFE, AE_CH_BL, AE_CH_BR, AE_CH_SL, AE_CH_SR}, 8);
  Check("5.1(side)", {AE_CH_FL, AE_CH_FR, AE_CH_FC, AE_CH_LFE, AE_CH_SL, AE_CH_SR}, 6);
  Check("5.1", {AE_CH_FL, AE_CH_FR, AE_CH_FC, AE_CH_LFE, AE_CH_BL, AE_CH_BR}, 6);
  Check("stereo", {AE_CH_FL, AE_CH_FR}, 2);
}
"""
        replacements = {
            "CAPTURE": capture,
            "CONFIGURE": configure,
            "MAPPING": method(utility, "CAEChannelInfo CAEUtil::GetAEChannelLayout("),
            "COUNT_BITS": method(codec, "static unsigned count_bits("),
            "BUILD_MAP": method(codec, "void CDVDAudioCodecFFmpeg::BuildChannelMap("),
        }
        for marker, body in replacements.items():
            harness = harness.replace(marker, body)
        compiler = shutil.which("clang++-18") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++20 compiler is required")
        flags = subprocess.check_output(
            ["pkg-config", "--cflags", "--libs", "libavcodec", "libavformat", "libavutil"],
            text=True,
        )
        with tempfile.TemporaryDirectory(prefix="audio-channel-layout-") as directory:
            path = Path(directory)
            source = path / "layout.cpp"
            source.write_text(harness)
            output = path / "layout"
            subprocess.run(
                [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                 "-fsanitize=address,undefined", "-g", "-I" + str(ROOT / "xbmc"),
                 str(source),
                 str(ROOT / "xbmc/cores/AudioEngine/Utils/AEChannelInfo.cpp"),
                 *shlex.split(flags), "-o", str(output)],
                check=True,
            )
            subprocess.run([str(output)], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
