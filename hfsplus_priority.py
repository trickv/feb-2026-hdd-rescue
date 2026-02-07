#!/usr/bin/env python3
"""
Parse HFS+ allocation file to create a prioritized ddrescue recovery plan.
Cross-references with existing ddrescue mapfile to find unrescued used blocks.
"""

import struct
import sys
import os
from pathlib import Path
from typing import List, Tuple, Optional


# ANSI colors
RED = '\033[91m'
GREEN = '\033[92m'
YELLOW = '\033[93m'
CYAN = '\033[96m'
RESET = '\033[0m'


def read_volume_header(device: str) -> dict:
    """Read HFS+ volume header from device."""
    with open(device, 'rb') as f:
        # Volume header is at offset 1024
        f.seek(1024)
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


def read_allocation_bitmap(device: str, header: dict) -> bytes:
    """Read the allocation bitmap from the device."""
    block_size = header['block_size']
    extents = header['alloc_extents']

    bitmap_data = b''
    with open(device, 'rb') as f:
        for start_block, block_count in extents:
            offset = start_block * block_size
            size = block_count * block_size
            f.seek(offset)
            bitmap_data += f.read(size)

    # Trim to logical size
    return bitmap_data[:header['alloc_logical_size']]


def get_used_blocks(bitmap: bytes, total_blocks: int) -> List[int]:
    """Parse bitmap and return list of used block numbers."""
    used_blocks = []

    for block_num in range(total_blocks):
        byte_index = block_num // 8
        bit_index = 7 - (block_num % 8)  # Big-endian bit order

        if byte_index >= len(bitmap):
            break

        if (bitmap[byte_index] >> bit_index) & 1:
            used_blocks.append(block_num)

    return used_blocks


def blocks_to_byte_ranges(blocks: List[int], block_size: int) -> List[Tuple[int, int]]:
    """Convert block numbers to contiguous byte ranges (start, size)."""
    if not blocks:
        return []

    ranges = []
    blocks = sorted(blocks)

    range_start = blocks[0]
    range_end = blocks[0]

    for block in blocks[1:]:
        if block == range_end + 1:
            # Contiguous
            range_end = block
        else:
            # Gap - save current range and start new one
            start_byte = range_start * block_size
            size_bytes = (range_end - range_start + 1) * block_size
            ranges.append((start_byte, size_bytes))
            range_start = block
            range_end = block

    # Don't forget the last range
    start_byte = range_start * block_size
    size_bytes = (range_end - range_start + 1) * block_size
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


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description='Generate ddrescue commands for unrescued HFS+ used blocks'
    )
    parser.add_argument('--source', default='/dev/sdb',
                       help='Source device (default: /dev/sdb)')
    parser.add_argument('--target', default='/dev/sdc',
                       help='Target device (default: /dev/sdc)')
    parser.add_argument('--mapfile', default='rescue.log',
                       help='Existing ddrescue mapfile (default: rescue.log)')
    parser.add_argument('--output', default='priority_rescue.sh',
                       help='Output script file (default: priority_rescue.sh)')
    parser.add_argument('--min-size', type=int, default=1024*1024,
                       help='Minimum range size in bytes (default: 1MB)')
    parser.add_argument('--analyze-only', action='store_true',
                       help='Only analyze, do not generate script')

    args = parser.parse_args()

    # Read from target device (the recovered copy) for filesystem metadata
    print(f"{CYAN}Reading HFS+ volume header from {args.target}...{RESET}")
    try:
        header = read_volume_header(args.target)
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
        bitmap = read_allocation_bitmap(args.target, header)
        print(f"  Bitmap size: {format_size(len(bitmap))}")
    except Exception as e:
        print(f"{RED}Error reading allocation bitmap: {e}{RESET}")
        sys.exit(1)

    print(f"\n{CYAN}Parsing used blocks...{RESET}")
    used_blocks = get_used_blocks(bitmap, header['total_blocks'])
    print(f"  Found {len(used_blocks):,} used blocks")

    print(f"\n{CYAN}Converting to byte ranges...{RESET}")
    used_ranges = blocks_to_byte_ranges(used_blocks, header['block_size'])
    print(f"  {len(used_ranges):,} contiguous ranges")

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

    print(f"\n{GREEN}Summary:{RESET}")
    print(f"  Total used space: {format_size(total_used_bytes)}")
    print(f"  Already rescued: {format_size(total_rescued_bytes)} ({100*total_rescued_bytes/total_used_bytes:.1f}%)")
    print(f"  Still needed: {format_size(total_used_bytes - total_rescued_bytes)} ({100*(total_used_bytes - total_rescued_bytes)/total_used_bytes:.1f}%)")
    print(f"  Ranges to process: {len(unrescued_ranges)}")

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

        for i, (start, size, rescued, unrescued) in enumerate(unrescued_ranges):
            f.write(f"echo \"=== Range {i+1}/{len(unrescued_ranges)}: {format_size(start)} + {format_size(size)} ({format_size(unrescued)} unrescued) ===\"\n")
            f.write(f"ddrescue -f -r1 -i {start} -s {size} {args.source} {args.target} {args.mapfile}\n")
            f.write("sleep 2\n\n")

        f.write("echo \"=== Priority rescue complete ===\"\n")
        f.write(f"ddrescuelog {args.mapfile}\n")

    os.chmod(args.output, 0o755)
    print(f"{GREEN}Script generated: {args.output}{RESET}")
    print(f"\nRun with: sudo ./{args.output}")


if __name__ == "__main__":
    main()
