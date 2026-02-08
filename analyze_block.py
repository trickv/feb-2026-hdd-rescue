#!/usr/bin/env python3
"""
Analyze a byte range from a disk/image to determine what kind of data it contains.
Takes the same -i and -s parameters as ddrescue.
"""

import argparse
import subprocess
import math
import sys
import os
from collections import Counter
from typing import Tuple, Dict, List

# ANSI colors
RED = '\033[91m'
GREEN = '\033[92m'
YELLOW = '\033[93m'
CYAN = '\033[96m'
MAGENTA = '\033[95m'
RESET = '\033[0m'


def format_size(bytes_val: int) -> str:
    """Format bytes into human-readable size."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if bytes_val < 1024.0:
            return f"{bytes_val:.2f} {unit}"
        bytes_val /= 1024.0
    return f"{bytes_val:.2f} PB"


def parse_size(size_str: str) -> int:
    """Parse size string with optional suffix (K, M, G, T)."""
    size_str = size_str.strip().upper()
    multipliers = {
        'K': 1024,
        'KI': 1024,
        'KB': 1024,
        'M': 1024**2,
        'MI': 1024**2,
        'MB': 1024**2,
        'G': 1024**3,
        'GI': 1024**3,
        'GB': 1024**3,
        'T': 1024**4,
        'TI': 1024**4,
        'TB': 1024**4,
    }

    for suffix, mult in sorted(multipliers.items(), key=lambda x: -len(x[0])):
        if size_str.endswith(suffix):
            return int(float(size_str[:-len(suffix)]) * mult)

    return int(size_str)


def calculate_entropy(data: bytes) -> float:
    """Calculate Shannon entropy of data (0-8 bits)."""
    if not data:
        return 0.0

    freq = Counter(data)
    length = len(data)

    entropy = 0.0
    for count in freq.values():
        if count > 0:
            p = count / length
            entropy -= p * math.log2(p)

    return entropy


def analyze_patterns(data: bytes) -> Dict:
    """Analyze data for patterns and repetition."""
    result = {
        'is_all_zeros': False,
        'is_all_same_byte': False,
        'same_byte_value': None,
        'repeating_pattern': None,
        'repeating_pattern_length': 0,
    }

    if not data:
        return result

    # Check for all zeros
    if all(b == 0 for b in data):
        result['is_all_zeros'] = True
        result['is_all_same_byte'] = True
        result['same_byte_value'] = 0
        return result

    # Check for all same byte
    first_byte = data[0]
    if all(b == first_byte for b in data):
        result['is_all_same_byte'] = True
        result['same_byte_value'] = first_byte
        return result

    # Check for short repeating patterns (1-64 bytes)
    for pattern_len in range(1, min(65, len(data) // 2)):
        pattern = data[:pattern_len]
        is_repeating = True
        for i in range(0, len(data) - pattern_len, pattern_len):
            if data[i:i+pattern_len] != pattern:
                is_repeating = False
                break
        if is_repeating:
            result['repeating_pattern'] = pattern
            result['repeating_pattern_length'] = pattern_len
            break

    return result


def get_byte_distribution(data: bytes) -> Dict[int, int]:
    """Get distribution of byte values."""
    return dict(Counter(data))


def run_strings(device: str, offset: int, size: int, min_len: int = 8) -> List[str]:
    """Run strings on a byte range."""
    try:
        # Use dd to extract range and pipe to strings
        dd_cmd = f"dd if={device} bs=1M skip={offset // (1024*1024)} count={size // (1024*1024) + 1} 2>/dev/null"
        strings_cmd = f"strings -n {min_len}"

        result = subprocess.run(
            f"{dd_cmd} | {strings_cmd} | head -100",
            shell=True,
            capture_output=True,
            text=True,
            timeout=60
        )

        strings_found = result.stdout.strip().split('\n')
        return [s for s in strings_found if s]
    except Exception as e:
        return [f"Error running strings: {e}"]


def detect_file_signatures(data: bytes) -> List[Tuple[int, str]]:
    """Detect common file signatures/magic bytes."""
    signatures = {
        b'\x89PNG\r\n\x1a\n': 'PNG image',
        b'\xff\xd8\xff': 'JPEG image',
        b'GIF87a': 'GIF image (87a)',
        b'GIF89a': 'GIF image (89a)',
        b'PK\x03\x04': 'ZIP archive (or DOCX/XLSX/JAR)',
        b'PK\x05\x06': 'ZIP archive (empty)',
        b'\x1f\x8b': 'GZIP compressed',
        b'BZh': 'BZIP2 compressed',
        b'\xfd7zXZ\x00': 'XZ compressed',
        b'Rar!\x1a\x07': 'RAR archive',
        b'\x7fELF': 'ELF executable',
        b'MZ': 'DOS/Windows executable',
        b'%PDF': 'PDF document',
        b'{\rtf': 'RTF document',
        b'SQLite format 3': 'SQLite database',
        b'<!DOCTYPE': 'HTML document',
        b'<html': 'HTML document',
        b'<?xml': 'XML document',
        b'\x00\x00\x00\x14ftypqt': 'QuickTime video',
        b'\x00\x00\x00\x18ftypmp4': 'MP4 video',
        b'\x00\x00\x00\x1cftypisom': 'MP4 video (isom)',
        b'ID3': 'MP3 audio (ID3 tag)',
        b'\xff\xfb': 'MP3 audio',
        b'\xff\xfa': 'MP3 audio',
        b'OggS': 'OGG audio/video',
        b'RIFF': 'RIFF container (WAV/AVI)',
        b'ftyp': 'QuickTime/MP4 (offset)',
        b'\x00\x00\x01\xba': 'MPEG video',
        b'\x00\x00\x01\xb3': 'MPEG video',
        b'BM': 'BMP image',
        b'II*\x00': 'TIFF image (little-endian)',
        b'MM\x00*': 'TIFF image (big-endian)',
        b'\x00\x01\x00\x00': 'TrueType font or ICO',
        b'wOFF': 'WOFF font',
        b'\xca\xfe\xba\xbe': 'Mach-O fat binary / Java class',
        b'\xfe\xed\xfa\xce': 'Mach-O 32-bit',
        b'\xfe\xed\xfa\xcf': 'Mach-O 64-bit',
        b'\xcf\xfa\xed\xfe': 'Mach-O 64-bit (little-endian)',
        b'\xce\xfa\xed\xfe': 'Mach-O 32-bit (little-endian)',
        b'BOBO': 'HFS+ B-tree node',
        b'\x48\x2b\x00\x04': 'HFS+ volume header',
        b'H+\x00\x04': 'HFS+ volume header',
    }

    found = []

    # Check at start
    for sig, desc in signatures.items():
        if data[:len(sig)] == sig:
            found.append((0, desc))

    # Scan for signatures in data (sample every 512 bytes for speed)
    for offset in range(0, min(len(data), 1024*1024), 512):
        chunk = data[offset:offset+32]
        for sig, desc in signatures.items():
            if chunk[:len(sig)] == sig:
                if not any(d == desc and abs(o - offset) < 4096 for o, d in found):
                    found.append((offset, desc))

    return found


def main():
    parser = argparse.ArgumentParser(
        description='Analyze a byte range from a disk/image'
    )
    parser.add_argument('device', nargs='?', default='/dev/sdc',
                       help='Device or image to analyze (default: /dev/sdc)')
    parser.add_argument('-i', '--input-position', required=True,
                       help='Starting byte position (same as ddrescue -i)')
    parser.add_argument('-s', '--size', required=True,
                       help='Size in bytes (same as ddrescue -s)')
    parser.add_argument('--sample-size', type=int, default=10*1024*1024,
                       help='Sample size for analysis in bytes (default: 10MB)')

    args = parser.parse_args()

    offset = parse_size(args.input_position)
    size = parse_size(args.size)
    sample_size = min(args.sample_size, size)

    print(f"\n{CYAN}=== Block Analysis ==={RESET}")
    print(f"Device: {args.device}")
    print(f"Offset: {offset:,} bytes ({format_size(offset)})")
    print(f"Size: {size:,} bytes ({format_size(size)})")
    print(f"Sample size: {format_size(sample_size)}")

    # Read sample from start, middle, and end
    print(f"\n{CYAN}Reading samples...{RESET}")

    samples = []
    sample_positions = [
        ('start', offset),
        ('middle', offset + size // 2),
        ('end', offset + size - min(sample_size // 3, size // 3)),
    ]

    try:
        with open(args.device, 'rb') as f:
            for name, pos in sample_positions:
                f.seek(pos)
                chunk_size = min(sample_size // 3, size // 3)
                data = f.read(chunk_size)
                samples.append((name, pos, data))
                print(f"  Read {format_size(len(data))} from {name} (offset {pos:,})")
    except PermissionError:
        print(f"{RED}Error: Permission denied. Run with sudo.{RESET}")
        sys.exit(1)
    except Exception as e:
        print(f"{RED}Error reading device: {e}{RESET}")
        sys.exit(1)

    # Combine samples for overall analysis
    combined_data = b''.join(d for _, _, d in samples)

    # Pattern analysis
    print(f"\n{CYAN}=== Pattern Analysis ==={RESET}")

    for name, pos, data in samples:
        patterns = analyze_patterns(data)
        print(f"\n{YELLOW}{name.upper()} section:{RESET}")

        if patterns['is_all_zeros']:
            print(f"  {GREEN}All zeros{RESET}")
        elif patterns['is_all_same_byte']:
            print(f"  {GREEN}All same byte: 0x{patterns['same_byte_value']:02x}{RESET}")
        elif patterns['repeating_pattern']:
            pat = patterns['repeating_pattern']
            print(f"  {GREEN}Repeating pattern ({patterns['repeating_pattern_length']} bytes):{RESET}")
            print(f"    {pat[:32].hex()}" + ("..." if len(pat) > 32 else ""))
        else:
            print(f"  No simple repeating pattern detected")

    # Entropy analysis
    print(f"\n{CYAN}=== Entropy Analysis ==={RESET}")
    print(f"(0 = no randomness, 8 = maximum randomness/encryption/compression)")

    for name, pos, data in samples:
        entropy = calculate_entropy(data)
        if entropy < 1:
            color = GREEN
            desc = "very low (empty/zeros/repetitive)"
        elif entropy < 4:
            color = YELLOW
            desc = "low (sparse data, lots of zeros)"
        elif entropy < 6:
            color = YELLOW
            desc = "medium (text, structured data)"
        elif entropy < 7.5:
            color = MAGENTA
            desc = "high (binary data, executables)"
        else:
            color = RED
            desc = "very high (compressed/encrypted)"

        print(f"  {name}: {color}{entropy:.2f} bits{RESET} - {desc}")

    # Byte distribution summary
    print(f"\n{CYAN}=== Byte Distribution ==={RESET}")
    dist = get_byte_distribution(combined_data)
    total = len(combined_data)

    # Count zeros
    zero_count = dist.get(0, 0)
    zero_pct = 100 * zero_count / total if total > 0 else 0
    print(f"  Zero bytes: {zero_count:,} ({zero_pct:.1f}%)")

    # Count unique byte values
    unique_bytes = len(dist)
    print(f"  Unique byte values: {unique_bytes}/256")

    # Top 5 most common bytes
    top_bytes = sorted(dist.items(), key=lambda x: -x[1])[:5]
    print(f"  Most common bytes:")
    for byte_val, count in top_bytes:
        pct = 100 * count / total
        if byte_val == 0:
            desc = "NULL"
        elif 32 <= byte_val < 127:
            desc = f"'{chr(byte_val)}'"
        else:
            desc = ""
        print(f"    0x{byte_val:02x} {desc}: {count:,} ({pct:.1f}%)")

    # File signatures
    print(f"\n{CYAN}=== File Signatures Detected ==={RESET}")
    sigs = detect_file_signatures(combined_data)
    if sigs:
        for sig_offset, desc in sigs[:20]:  # Limit to 20
            abs_offset = offset + sig_offset
            print(f"  {GREEN}+{sig_offset:,}{RESET} (abs: {abs_offset:,}): {desc}")
    else:
        print(f"  No common file signatures found in sample")

    # Strings
    print(f"\n{CYAN}=== Strings Found (min 8 chars) ==={RESET}")
    strings_found = run_strings(args.device, offset, size)

    if strings_found and strings_found[0]:
        # Show first 20 strings
        shown = 0
        for s in strings_found[:20]:
            if s and len(s) >= 8:
                # Truncate long strings
                if len(s) > 80:
                    s = s[:80] + "..."
                print(f"  {s}")
                shown += 1

        if len(strings_found) > 20:
            print(f"  ... and {len(strings_found) - 20} more strings")

        if shown == 0:
            print(f"  No significant strings found")
    else:
        print(f"  No strings found")

    # Summary
    print(f"\n{CYAN}=== Summary ==={RESET}")
    avg_entropy = sum(calculate_entropy(d) for _, _, d in samples) / len(samples)

    if zero_pct > 99:
        print(f"  {GREEN}Block is essentially empty (>99% zeros){RESET}")
        print(f"  This is likely unallocated space or a sparse file region")
    elif zero_pct > 90:
        print(f"  {YELLOW}Block is mostly empty ({zero_pct:.0f}% zeros){RESET}")
        print(f"  May contain sparse data or deleted file remnants")
    elif avg_entropy > 7.5:
        print(f"  {RED}Block contains high-entropy data{RESET}")
        print(f"  Likely compressed, encrypted, or media files")
    elif avg_entropy > 5:
        print(f"  {YELLOW}Block contains binary data{RESET}")
        print(f"  Could be executables, libraries, or structured binary files")
    elif avg_entropy > 2:
        print(f"  {GREEN}Block contains text or structured data{RESET}")
        if strings_found:
            print(f"  Found {len(strings_found)} text strings")
    else:
        print(f"  {YELLOW}Block has low entropy - may be repetitive data{RESET}")

    if sigs:
        print(f"  Detected {len(sigs)} file signature(s)")

    print()


if __name__ == "__main__":
    main()
