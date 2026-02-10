#!/usr/bin/env python3
"""
Parse HFS+ allocation file to create a prioritized ddrescue recovery plan.
Cross-references with existing ddrescue mapfile to find unrescued used blocks.

Handles the case where HFS+ is on a partition (e.g., /dev/sdb2) but ddrescue
is operating on the full disk (/dev/sdb).
"""

import struct
import sys
import os
import subprocess
import json
from pathlib import Path
from typing import List, Tuple, Optional

try:
    import paho.mqtt.client as mqtt
    MQTT_AVAILABLE = True
except ImportError:
    MQTT_AVAILABLE = False


# MQTT Configuration
MQTT_HOST = "litecoin"
MQTT_PORT = 1883
MQTT_USER = "x"
MQTT_PASS = "x"
MQTT_BASE_TOPIC = "hddrescue"
MQTT_DISCOVERY_PREFIX = "homeassistant"


# ANSI colors
RED = '\033[91m'
GREEN = '\033[92m'
YELLOW = '\033[93m'
CYAN = '\033[96m'
RESET = '\033[0m'


def get_partition_offset(partition: str) -> int:
    """Get the byte offset of a partition on its parent disk."""
    # Try using sysfs first
    # e.g., /dev/sdb2 -> /sys/class/block/sdb2/start
    part_name = os.path.basename(partition)
    sysfs_path = f"/sys/class/block/{part_name}/start"

    if os.path.exists(sysfs_path):
        with open(sysfs_path, 'r') as f:
            start_sector = int(f.read().strip())
            # Assume 512-byte sectors (standard)
            return start_sector * 512

    # Fallback: try fdisk
    try:
        result = subprocess.run(
            ['fdisk', '-l', '-o', 'Device,Start', partition.rstrip('0123456789')],
            capture_output=True, text=True
        )
        for line in result.stdout.split('\n'):
            if partition in line:
                parts = line.split()
                if len(parts) >= 2:
                    start_sector = int(parts[1])
                    return start_sector * 512
    except Exception:
        pass

    raise ValueError(f"Could not determine partition offset for {partition}")


def read_volume_header(device: str, partition_offset: int = 0) -> dict:
    """Read HFS+ volume header from device."""
    with open(device, 'rb') as f:
        # Volume header is at offset 1024 from partition start
        f.seek(partition_offset + 1024)
        header_data = f.read(512)

    # Parse key fields (all big-endian)
    signature = header_data[0:2]
    if signature not in (b'H+', b'HX'):
        raise ValueError(f"Not an HFS+ volume. Signature: {signature}")

    version = struct.unpack('>H', header_data[2:4])[0]

    # Block info at specific offsets
    block_size = struct.unpack('>I', header_data[40:44])[0]
    total_blocks = struct.unpack('>I', header_data[44:48])[0]
    free_blocks = struct.unpack('>I', header_data[48:52])[0]

    # Allocation file fork data starts at offset 112
    # HFSPlusForkData: logicalSize(8) + clumpSize(4) + totalBlocks(4) + extents(8*8=64)
    alloc_offset = 112
    alloc_logical_size = struct.unpack('>Q', header_data[alloc_offset:alloc_offset+8])[0]
    alloc_total_blocks = struct.unpack('>I', header_data[alloc_offset+12:alloc_offset+16])[0]

    # Parse first 8 extents (each extent: startBlock(4) + blockCount(4))
    extents = []
    ext_offset = alloc_offset + 16
    for i in range(8):
        start_block = struct.unpack('>I', header_data[ext_offset:ext_offset+4])[0]
        block_count = struct.unpack('>I', header_data[ext_offset+4:ext_offset+8])[0]
        if block_count > 0:
            extents.append((start_block, block_count))
        ext_offset += 8

    return {
        'signature': signature.decode('ascii'),
        'version': version,
        'block_size': block_size,
        'total_blocks': total_blocks,
        'free_blocks': free_blocks,
        'used_blocks': total_blocks - free_blocks,
        'alloc_logical_size': alloc_logical_size,
        'alloc_extents': extents
    }


def read_allocation_bitmap(device: str, header: dict, partition_offset: int = 0) -> bytes:
    """Read the allocation bitmap from the device."""
    block_size = header['block_size']
    extents = header['alloc_extents']

    bitmap_data = b''
    with open(device, 'rb') as f:
        for start_block, block_count in extents:
            # Add partition offset to get absolute disk position
            offset = partition_offset + (start_block * block_size)
            size = block_count * block_size
            f.seek(offset)
            bitmap_data += f.read(size)

    # Trim to logical size
    return bitmap_data[:header['alloc_logical_size']]


def scan_bitmap_for_ranges(bitmap: bytes, total_blocks: int, block_size: int, partition_offset: int = 0) -> List[Tuple[int, int]]:
    """
    Scan bitmap directly for contiguous runs of used blocks and convert to byte ranges.

    Memory efficient: doesn't create intermediate list of all block numbers.
    Returns list of (start_byte, size_bytes) tuples with partition offset applied.
    """
    ranges = []

    in_range = False
    range_start_block = 0

    for block_num in range(total_blocks):
        byte_index = block_num // 8
        bit_index = 7 - (block_num % 8)  # Big-endian bit order

        if byte_index >= len(bitmap):
            break

        is_used = (bitmap[byte_index] >> bit_index) & 1

        if is_used:
            if not in_range:
                # Start a new range
                range_start_block = block_num
                in_range = True
            # else: continue current range
        else:
            if in_range:
                # End current range
                start_byte = partition_offset + (range_start_block * block_size)
                size_bytes = (block_num - range_start_block) * block_size
                ranges.append((start_byte, size_bytes))
                in_range = False

    # Don't forget final range if we ended while in a range
    if in_range:
        start_byte = partition_offset + (range_start_block * block_size)
        size_bytes = (total_blocks - range_start_block) * block_size
        ranges.append((start_byte, size_bytes))

    return ranges


def parse_ddrescue_mapfile(mapfile: str) -> List[Tuple[int, int, str]]:
    """Parse ddrescue mapfile and return list of (pos, size, status) tuples."""
    regions = []

    with open(mapfile, 'r') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue

            parts = line.split()
            if len(parts) >= 3:
                try:
                    pos = int(parts[0], 16)
                    size = int(parts[1], 16)
                    status = parts[2]
                    regions.append((pos, size, status))
                except ValueError:
                    continue

    return regions


def is_range_rescued(start: int, size: int, mapfile_regions: List[Tuple[int, int, str]]) -> Tuple[bool, int]:
    """
    Check if a byte range is fully rescued.
    Returns (is_fully_rescued, bytes_rescued).
    """
    end = start + size
    rescued_bytes = 0

    for pos, region_size, status in mapfile_regions:
        region_end = pos + region_size

        # Check for overlap
        overlap_start = max(start, pos)
        overlap_end = min(end, region_end)

        if overlap_start < overlap_end and status == '+':
            rescued_bytes += overlap_end - overlap_start

    return (rescued_bytes == size, rescued_bytes)


def format_size(bytes_val: int) -> str:
    """Format bytes into human-readable size."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if bytes_val < 1024.0:
            return f"{bytes_val:.2f} {unit}"
        bytes_val /= 1024.0
    return f"{bytes_val:.2f} PB"


def publish_mqtt_metrics(total_used_bytes: int, total_rescued_bytes: int,
                         still_needed_bytes: int, ranges_to_process: int):
    """Publish recovery metrics to MQTT with Home Assistant discovery."""
    if not MQTT_AVAILABLE:
        print(f"{YELLOW}MQTT not available (pip install paho-mqtt){RESET}")
        return False

    try:
        client = mqtt.Client(client_id="hddrescue_priority")
        client.username_pw_set(MQTT_USER, MQTT_PASS)
        client.connect(MQTT_HOST, MQTT_PORT, 60)

        # Calculate percentage
        rescue_pct = 100 * total_rescued_bytes / total_used_bytes if total_used_bytes > 0 else 0

        # Define sensors for Home Assistant discovery
        sensors = [
            {
                "id": "total_used",
                "name": "HDD Rescue Total Used",
                "value": total_used_bytes,
                "unit": "B",
                "device_class": "data_size",
                "icon": "mdi:harddisk",
            },
            {
                "id": "rescued",
                "name": "HDD Rescue Rescued",
                "value": total_rescued_bytes,
                "unit": "B",
                "device_class": "data_size",
                "icon": "mdi:check-circle",
            },
            {
                "id": "still_needed",
                "name": "HDD Rescue Still Needed",
                "value": still_needed_bytes,
                "unit": "B",
                "device_class": "data_size",
                "icon": "mdi:alert-circle",
            },
            {
                "id": "rescue_percent",
                "name": "HDD Rescue Progress",
                "value": round(rescue_pct, 2),
                "unit": "%",
                "icon": "mdi:percent",
            },
            {
                "id": "ranges_remaining",
                "name": "HDD Rescue Ranges Remaining",
                "value": ranges_to_process,
                "unit": "ranges",
                "icon": "mdi:format-list-numbered",
            },
        ]

        # Publish discovery configs and values
        for sensor in sensors:
            # Discovery topic
            discovery_topic = f"{MQTT_DISCOVERY_PREFIX}/sensor/{MQTT_BASE_TOPIC}_{sensor['id']}/config"
            state_topic = f"{MQTT_BASE_TOPIC}/{sensor['id']}"

            # Discovery payload
            discovery_payload = {
                "name": sensor["name"],
                "state_topic": state_topic,
                "unique_id": f"hddrescue_{sensor['id']}",
                "icon": sensor["icon"],
                "unit_of_measurement": sensor["unit"],
                "device": {
                    "identifiers": ["hddrescue_recovery"],
                    "name": "HDD Rescue",
                    "model": "ddrescue recovery",
                    "manufacturer": "Custom",
                },
            }

            if "device_class" in sensor:
                discovery_payload["device_class"] = sensor["device_class"]

            # Publish discovery config (retained)
            client.publish(discovery_topic, json.dumps(discovery_payload), retain=True)

            # Publish state value
            client.publish(state_topic, sensor["value"], retain=True)

        client.disconnect()
        print(f"{GREEN}Published metrics to MQTT{RESET}")
        return True

    except Exception as e:
        print(f"{RED}MQTT publish failed: {e}{RESET}")
        return False


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description='Generate ddrescue commands for unrescued HFS+ used blocks'
    )
    parser.add_argument('--source', default='/dev/sdb',
                       help='Source disk device (default: /dev/sdb)')
    parser.add_argument('--target', default='/dev/sdc',
                       help='Target disk device (default: /dev/sdc)')
    parser.add_argument('--partition', default='/dev/sdb2',
                       help='HFS+ partition to analyze (default: /dev/sdb2)')
    parser.add_argument('--mapfile', default='rescue.log',
                       help='Existing ddrescue mapfile (default: rescue.log)')
    parser.add_argument('--output', default='priority_rescue.sh',
                       help='Output script file (default: priority_rescue.sh)')
    parser.add_argument('--min-size', type=int, default=1024*1024,
                       help='Minimum range size in bytes (default: 1MB)')
    parser.add_argument('--analyze-only', action='store_true',
                       help='Only analyze, do not generate script')
    parser.add_argument('--mqtt', action='store_true',
                       help='Publish metrics to MQTT for Home Assistant')

    args = parser.parse_args()

    # Get partition offset
    print(f"{CYAN}Determining partition offset for {args.partition}...{RESET}")
    try:
        partition_offset = get_partition_offset(args.partition)
        print(f"  Partition starts at byte {partition_offset:,} ({format_size(partition_offset)})")
    except Exception as e:
        print(f"{RED}Error getting partition offset: {e}{RESET}")
        sys.exit(1)

    # Read from target device (the recovered copy) for filesystem metadata
    # Use partition offset since we're reading from full disk device
    target_disk = args.target.rstrip('0123456789')  # /dev/sdc2 -> /dev/sdc
    print(f"{CYAN}Reading HFS+ volume header from {target_disk} at offset {partition_offset}...{RESET}")
    try:
        header = read_volume_header(target_disk, partition_offset)
    except Exception as e:
        print(f"{RED}Error reading volume header: {e}{RESET}")
        sys.exit(1)

    print(f"\n{GREEN}HFS+ Volume Information:{RESET}")
    print(f"  Signature: {header['signature']}")
    print(f"  Block size: {format_size(header['block_size'])}")
    print(f"  Total blocks: {header['total_blocks']:,}")
    print(f"  Used blocks: {header['used_blocks']:,}")
    print(f"  Free blocks: {header['free_blocks']:,}")
    print(f"  Total size: {format_size(header['total_blocks'] * header['block_size'])}")
    print(f"  Used space: {format_size(header['used_blocks'] * header['block_size'])}")
    print(f"  Free space: {format_size(header['free_blocks'] * header['block_size'])}")

    print(f"\n{CYAN}Reading allocation bitmap...{RESET}")
    try:
        bitmap = read_allocation_bitmap(target_disk, header, partition_offset)
        print(f"  Bitmap size: {format_size(len(bitmap))}")
    except Exception as e:
        print(f"{RED}Error reading allocation bitmap: {e}{RESET}")
        sys.exit(1)

    print(f"\n{CYAN}Scanning bitmap for used block ranges (memory efficient)...{RESET}")
    used_ranges = scan_bitmap_for_ranges(bitmap, header['total_blocks'], header['block_size'], partition_offset)
    print(f"  Found {len(used_ranges):,} contiguous ranges")
    if used_ranges:
        print(f"  First range starts at: {format_size(used_ranges[0][0])}")
        print(f"  Last range ends at: {format_size(used_ranges[-1][0] + used_ranges[-1][1])}")

    print(f"\n{CYAN}Parsing existing mapfile: {args.mapfile}...{RESET}")
    try:
        mapfile_regions = parse_ddrescue_mapfile(args.mapfile)
        print(f"  Found {len(mapfile_regions)} regions in mapfile")
    except Exception as e:
        print(f"{RED}Error reading mapfile: {e}{RESET}")
        sys.exit(1)

    print(f"\n{CYAN}Cross-referencing used blocks with rescued data...{RESET}")

    unrescued_ranges = []
    total_used_bytes = 0
    total_rescued_bytes = 0

    for start, size in used_ranges:
        total_used_bytes += size
        is_rescued, rescued = is_range_rescued(start, size, mapfile_regions)
        total_rescued_bytes += rescued

        if not is_rescued:
            # Calculate unrescued portion
            unrescued_bytes = size - rescued
            if unrescued_bytes >= args.min_size:
                unrescued_ranges.append((start, size, rescued, unrescued_bytes))

    still_needed_bytes = total_used_bytes - total_rescued_bytes

    print(f"\n{GREEN}Summary:{RESET}")
    print(f"  Total used space: {format_size(total_used_bytes)}")
    print(f"  Already rescued: {format_size(total_rescued_bytes)} ({100*total_rescued_bytes/total_used_bytes:.1f}%)")
    print(f"  Still needed: {format_size(still_needed_bytes)} ({100*still_needed_bytes/total_used_bytes:.1f}%)")
    print(f"  Ranges to process: {len(unrescued_ranges)}")

    # Publish to MQTT if requested
    if args.mqtt:
        publish_mqtt_metrics(
            total_used_bytes=total_used_bytes,
            total_rescued_bytes=total_rescued_bytes,
            still_needed_bytes=still_needed_bytes,
            ranges_to_process=len(unrescued_ranges)
        )

    if args.analyze_only:
        print(f"\n{YELLOW}Analysis only mode - not generating script{RESET}")
        return

    # Sort by size (largest first) or by position
    unrescued_ranges.sort(key=lambda x: x[0])  # Sort by position

    print(f"\n{CYAN}Generating rescue script: {args.output}...{RESET}")

    with open(args.output, 'w') as f:
        f.write("#!/bin/bash\n")
        f.write("# Auto-generated ddrescue commands for unrescued HFS+ used blocks\n")
        f.write(f"# Source: {args.source}\n")
        f.write(f"# Target: {args.target}\n")
        f.write(f"# Total ranges: {len(unrescued_ranges)}\n")
        f.write(f"# Total unrescued used data: {format_size(total_used_bytes - total_rescued_bytes)}\n\n")

        # Add I/O check function
        f.write("# Function to check disk health and power cycle if needed\n")
        f.write("check_disk_and_power_cycle() {\n")
        f.write("  local START_POS=$1\n")
        f.write("  echo \"Checking disk I/O status...\"\n")
        f.write("  IO_ERROR=0\n")
        f.write("  \n")
        f.write("  # Test 1: Try to read 4K from current position\n")
        f.write("  SKIP_BLOCKS=$((START_POS / 4096))\n")
        f.write(f"  if ! dd if={args.source} bs=4096 count=1 skip=$SKIP_BLOCKS of=/dev/null 2>/dev/null; then\n")
        f.write("    echo \"dd test failed at position $START_POS - disk has I/O errors\"\n")
        f.write("    IO_ERROR=1\n")
        f.write("  fi\n")
        f.write("  \n")
        f.write("  # Test 2: Try to get disk size\n")
        f.write(f"  if ! blockdev --getsize64 {args.source} >/dev/null 2>&1; then\n")
        f.write("    echo \"blockdev test failed - disk has I/O errors\"\n")
        f.write("    IO_ERROR=1\n")
        f.write("  fi\n")
        f.write("  \n")
        f.write("  if [ $IO_ERROR -eq 1 ]; then\n")
        f.write("    echo \"I/O errors detected - power cycling drive...\"\n")
        f.write("    python3 /home/trick/hddrescue/power_cycle_drive.py\n")
        f.write("  else\n")
        f.write("    echo \"No I/O errors detected\"\n")
        f.write("  fi\n")
        f.write("}\n\n")

        for i, (start, size, rescued, unrescued) in enumerate(unrescued_ranges):
            f.write(f"echo \"=== Range {i+1}/{len(unrescued_ranges)}: {format_size(start)} + {format_size(size)} ({format_size(unrescued)} unrescued) ===\"\n")
            f.write(f"ddrescue -f -r1 -i {start} -s {size} {args.source} {args.target} {args.mapfile}\n")
            f.write(f"check_disk_and_power_cycle {start}\n")
            f.write("sleep 2\n\n")

        f.write("echo \"=== Priority rescue complete ===\"\n")
        f.write(f"ddrescuelog {args.mapfile}\n")

    os.chmod(args.output, 0o755)
    print(f"{GREEN}Script generated: {args.output}{RESET}")
    print(f"\nRun with: sudo ./{args.output}")


if __name__ == "__main__":
    main()
