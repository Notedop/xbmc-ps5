set(SOURCES AESinkPS5.cpp
            AudioCapabilityServicePS5.cpp
            AudioEdidPS5.cpp
            AudioMonitorPS5.cpp
            AudioNativeStreamPS5.cpp
            AudioSettingsPS5.cpp
            AudioCapabilitiesPS5.cpp)
set(HEADERS AESinkPS5.h
            AudioFormatPS5.h
            AudioCapabilityServicePS5.h
            AudioEdidPS5.h
            AudioMonitorPS5.h
            AudioNativeStreamPS5.h
            AudioSettingsPS5.h
            PcmChannelDiagnosticsPS5.h
            AudioCapabilitiesPS5.h)

core_add_library(platform_ps5_audio)
