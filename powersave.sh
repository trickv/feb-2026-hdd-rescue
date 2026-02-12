#!/bin/bash
# Set CPU to powersave mode, disable turbo boost, and optionally power off GPU

echo "Setting CPU governor to powersave..."
echo powersave | tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor

echo ""
echo "Disabling turbo boost..."

# Intel
if [ -f /sys/devices/system/cpu/intel_pstate/no_turbo ]; then
    echo 1 > /sys/devices/system/cpu/intel_pstate/no_turbo
    echo "Intel turbo boost disabled"
# AMD
elif [ -f /sys/devices/system/cpu/cpufreq/boost ]; then
    echo 0 > /sys/devices/system/cpu/cpufreq/boost
    echo "AMD boost disabled"
else
    echo "No turbo/boost control found"
fi

echo ""
echo "Current settings:"
echo "  Governor: $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor)"
echo "  Current freq: $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq) kHz"

if [ -f /sys/devices/system/cpu/intel_pstate/no_turbo ]; then
    echo "  Turbo disabled: $(cat /sys/devices/system/cpu/intel_pstate/no_turbo)"
elif [ -f /sys/devices/system/cpu/cpufreq/boost ]; then
    echo "  Boost enabled: $(cat /sys/devices/system/cpu/cpufreq/boost)"
fi

echo ""
echo "Powering off AMD GPU (Radeon RX 470/480/570/580)..."

# Remove HDMI audio device first
if [ -e /sys/bus/pci/devices/0000:01:00.1 ]; then
    echo 1 > /sys/bus/pci/devices/0000:01:00.1/remove
    echo "  Removed 01:00.1 (HDMI Audio)"
fi

# Remove GPU
if [ -e /sys/bus/pci/devices/0000:01:00.0 ]; then
    echo 1 > /sys/bus/pci/devices/0000:01:00.0/remove
    echo "  Removed 01:00.0 (GPU)"
else
    echo "  GPU already powered off or not found"
fi

echo ""
echo "To restore GPU later: echo 1 > /sys/bus/pci/rescan"
