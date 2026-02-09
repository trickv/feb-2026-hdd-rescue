#!/usr/bin/env python3
"""
Audit an HFS+ filesystem after ddrescue recovery.
Walks all files, tests readability, and generates a report.
"""

import argparse
import os
import sys
import json
import hashlib
import subprocess
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Tuple, Optional
from dataclasses import dataclass, field, asdict
from collections import defaultdict

# ANSI colors
RED = '\033[91m'
GREEN = '\033[92m'
YELLOW = '\033[93m'
CYAN = '\033[96m'
MAGENTA = '\033[95m'
RESET = '\033[0m'


@dataclass
class FileResult:
    path: str
    size: int
    status: str  # 'ok', 'error', 'partial', 'unreadable'
    error_message: str = ""
    bytes_read: int = 0
    md5: str = ""


@dataclass
class AuditReport:
    timestamp: str = ""
    mount_point: str = ""
    total_files: int = 0
    total_dirs: int = 0
    total_bytes: int = 0

    files_ok: int = 0
    files_error: int = 0
    files_partial: int = 0
    files_unreadable: int = 0

    bytes_ok: int = 0
    bytes_error: int = 0

    errors: List[FileResult] = field(default_factory=list)
    partial: List[FileResult] = field(default_factory=list)

    # By extension
    by_extension: Dict[str, Dict] = field(default_factory=dict)


def format_size(bytes_val: int) -> str:
    """Format bytes into human-readable size."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if bytes_val < 1024.0:
            return f"{bytes_val:.2f} {unit}"
        bytes_val /= 1024.0
    return f"{bytes_val:.2f} PB"


def test_file_readability(filepath: str, compute_hash: bool = False) -> FileResult:
    """Test if a file can be read completely."""
    result = FileResult(
        path=filepath,
        size=0,
        status='ok'
    )

    try:
        stat = os.stat(filepath)
        result.size = stat.st_size
    except OSError as e:
        result.status = 'unreadable'
        result.error_message = f"Cannot stat: {e}"
        return result

    if result.size == 0:
        result.status = 'ok'
        result.bytes_read = 0
        return result

    try:
        bytes_read = 0
        hasher = hashlib.md5() if compute_hash else None

        with open(filepath, 'rb') as f:
            while True:
                try:
                    chunk = f.read(1024 * 1024)  # 1MB chunks
                    if not chunk:
                        break
                    bytes_read += len(chunk)
                    if hasher:
                        hasher.update(chunk)
                except IOError as e:
                    result.status = 'partial'
                    result.error_message = f"Read error at byte {bytes_read}: {e}"
                    result.bytes_read = bytes_read
                    return result

        result.bytes_read = bytes_read

        if bytes_read < result.size:
            result.status = 'partial'
            result.error_message = f"Only read {bytes_read} of {result.size} bytes"
        else:
            result.status = 'ok'
            if hasher:
                result.md5 = hasher.hexdigest()

    except PermissionError as e:
        result.status = 'error'
        result.error_message = f"Permission denied: {e}"
    except OSError as e:
        result.status = 'error'
        result.error_message = f"OS error: {e}"
    except Exception as e:
        result.status = 'error'
        result.error_message = f"Unexpected error: {e}"

    return result


def get_extension(filepath: str) -> str:
    """Get lowercase file extension."""
    ext = os.path.splitext(filepath)[1].lower()
    return ext if ext else "(none)"


def walk_and_audit(mount_point: str, compute_hashes: bool = False,
                   progress_interval: int = 100) -> AuditReport:
    """Walk filesystem and audit all files."""
    report = AuditReport(
        timestamp=datetime.now().isoformat(),
        mount_point=mount_point
    )

    file_count = 0

    print(f"\n{CYAN}Walking filesystem: {mount_point}{RESET}")
    print(f"Computing MD5 hashes: {'yes' if compute_hashes else 'no'}")
    print()

    for root, dirs, files in os.walk(mount_point):
        report.total_dirs += len(dirs)

        for filename in files:
            filepath = os.path.join(root, filename)
            relative_path = os.path.relpath(filepath, mount_point)

            file_count += 1
            if file_count % progress_interval == 0:
                print(f"\r  Processed {file_count} files...", end='', flush=True)

            result = test_file_readability(filepath, compute_hashes)
            result.path = relative_path  # Store relative path

            report.total_files += 1
            report.total_bytes += result.size

            # Track by extension
            ext = get_extension(filename)
            if ext not in report.by_extension:
                report.by_extension[ext] = {
                    'count': 0, 'ok': 0, 'error': 0,
                    'bytes': 0, 'bytes_ok': 0
                }
            report.by_extension[ext]['count'] += 1
            report.by_extension[ext]['bytes'] += result.size

            if result.status == 'ok':
                report.files_ok += 1
                report.bytes_ok += result.size
                report.by_extension[ext]['ok'] += 1
                report.by_extension[ext]['bytes_ok'] += result.size
            elif result.status == 'partial':
                report.files_partial += 1
                report.bytes_error += (result.size - result.bytes_read)
                report.bytes_ok += result.bytes_read
                report.partial.append(result)
                report.by_extension[ext]['error'] += 1
            elif result.status == 'error':
                report.files_error += 1
                report.bytes_error += result.size
                report.errors.append(result)
                report.by_extension[ext]['error'] += 1
            elif result.status == 'unreadable':
                report.files_unreadable += 1
                report.bytes_error += result.size
                report.errors.append(result)
                report.by_extension[ext]['error'] += 1

    print(f"\r  Processed {file_count} files.      ")

    return report


def run_fsck(device: str, repair: bool = False) -> Tuple[int, str]:
    """Run fsck.hfsplus and capture output."""
    cmd = ['fsck.hfsplus']
    if repair:
        cmd.append('-y')
    else:
        cmd.append('-n')
    cmd.append(device)

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=3600  # 1 hour timeout
        )
        return result.returncode, result.stdout + result.stderr
    except FileNotFoundError:
        return -1, "fsck.hfsplus not found. Install hfsprogs package."
    except subprocess.TimeoutExpired:
        return -1, "fsck timed out after 1 hour"
    except Exception as e:
        return -1, f"Error running fsck: {e}"


def print_report(report: AuditReport):
    """Print a summary report to stdout."""
    print(f"\n{'='*70}")
    print(f"{CYAN}FILESYSTEM AUDIT REPORT{RESET}")
    print(f"{'='*70}")
    print(f"Timestamp: {report.timestamp}")
    print(f"Mount point: {report.mount_point}")

    print(f"\n{CYAN}--- File Statistics ---{RESET}")
    print(f"Total directories: {report.total_dirs:,}")
    print(f"Total files: {report.total_files:,}")
    print(f"Total size: {format_size(report.total_bytes)}")

    print(f"\n{CYAN}--- Integrity Results ---{RESET}")

    ok_pct = 100 * report.files_ok / report.total_files if report.total_files else 0
    print(f"{GREEN}Files OK:{RESET}         {report.files_ok:,} ({ok_pct:.1f}%)")

    if report.files_partial:
        partial_pct = 100 * report.files_partial / report.total_files
        print(f"{YELLOW}Files Partial:{RESET}    {report.files_partial:,} ({partial_pct:.1f}%)")

    if report.files_error:
        error_pct = 100 * report.files_error / report.total_files
        print(f"{RED}Files Error:{RESET}      {report.files_error:,} ({error_pct:.1f}%)")

    if report.files_unreadable:
        unread_pct = 100 * report.files_unreadable / report.total_files
        print(f"{RED}Files Unreadable:{RESET} {report.files_unreadable:,} ({unread_pct:.1f}%)")

    print(f"\n{CYAN}--- Data Recovery ---{RESET}")
    bytes_ok_pct = 100 * report.bytes_ok / report.total_bytes if report.total_bytes else 0
    print(f"{GREEN}Bytes recovered:{RESET}  {format_size(report.bytes_ok)} ({bytes_ok_pct:.1f}%)")

    if report.bytes_error:
        bytes_err_pct = 100 * report.bytes_error / report.total_bytes if report.total_bytes else 0
        print(f"{RED}Bytes lost/error:{RESET} {format_size(report.bytes_error)} ({bytes_err_pct:.1f}%)")

    # Top problematic extensions
    if report.errors or report.partial:
        print(f"\n{CYAN}--- Problems by File Type ---{RESET}")

        ext_problems = []
        for ext, stats in report.by_extension.items():
            if stats['error'] > 0:
                ext_problems.append((ext, stats['error'], stats['count'], stats['bytes'] - stats['bytes_ok']))

        ext_problems.sort(key=lambda x: -x[1])

        for ext, errors, total, bytes_lost in ext_problems[:10]:
            print(f"  {ext}: {errors}/{total} files with errors ({format_size(bytes_lost)} affected)")

    # List error files
    if report.errors:
        print(f"\n{CYAN}--- Files with Errors (first 50) ---{RESET}")
        for result in report.errors[:50]:
            print(f"  {RED}[ERROR]{RESET} {result.path}")
            print(f"         {result.error_message}")

    if report.partial:
        print(f"\n{CYAN}--- Partially Recovered Files (first 50) ---{RESET}")
        for result in report.partial[:50]:
            pct = 100 * result.bytes_read / result.size if result.size else 0
            print(f"  {YELLOW}[PARTIAL]{RESET} {result.path}")
            print(f"           {format_size(result.bytes_read)}/{format_size(result.size)} ({pct:.1f}%) - {result.error_message}")

    print(f"\n{'='*70}")


def save_report(report: AuditReport, output_file: str):
    """Save report to JSON file."""
    # Convert to dict for JSON
    report_dict = {
        'timestamp': report.timestamp,
        'mount_point': report.mount_point,
        'summary': {
            'total_files': report.total_files,
            'total_dirs': report.total_dirs,
            'total_bytes': report.total_bytes,
            'files_ok': report.files_ok,
            'files_error': report.files_error,
            'files_partial': report.files_partial,
            'files_unreadable': report.files_unreadable,
            'bytes_ok': report.bytes_ok,
            'bytes_error': report.bytes_error,
            'recovery_percentage': 100 * report.bytes_ok / report.total_bytes if report.total_bytes else 0,
        },
        'by_extension': report.by_extension,
        'errors': [asdict(e) for e in report.errors],
        'partial': [asdict(p) for p in report.partial],
    }

    with open(output_file, 'w') as f:
        json.dump(report_dict, f, indent=2)

    print(f"\nDetailed report saved to: {output_file}")


def generate_owner_report(report: AuditReport, output_file: str):
    """Generate a human-readable report for the data owner."""
    with open(output_file, 'w') as f:
        f.write("=" * 70 + "\n")
        f.write("DATA RECOVERY REPORT\n")
        f.write("=" * 70 + "\n\n")

        f.write(f"Date: {report.timestamp}\n")
        f.write(f"Source: {report.mount_point}\n\n")

        f.write("-" * 40 + "\n")
        f.write("SUMMARY\n")
        f.write("-" * 40 + "\n\n")

        f.write(f"Total files found: {report.total_files:,}\n")
        f.write(f"Total data size: {format_size(report.total_bytes)}\n\n")

        ok_pct = 100 * report.files_ok / report.total_files if report.total_files else 0
        f.write(f"Files fully recovered: {report.files_ok:,} ({ok_pct:.1f}%)\n")

        problem_files = report.files_error + report.files_partial + report.files_unreadable
        if problem_files:
            problem_pct = 100 * problem_files / report.total_files
            f.write(f"Files with issues: {problem_files:,} ({problem_pct:.1f}%)\n")

        bytes_ok_pct = 100 * report.bytes_ok / report.total_bytes if report.total_bytes else 0
        f.write(f"\nData recovered: {format_size(report.bytes_ok)} ({bytes_ok_pct:.1f}%)\n")

        if report.bytes_error:
            f.write(f"Data lost/unrecoverable: {format_size(report.bytes_error)}\n")

        if report.errors or report.partial:
            f.write("\n" + "-" * 40 + "\n")
            f.write("FILES WITH PROBLEMS\n")
            f.write("-" * 40 + "\n\n")

            all_problems = report.errors + report.partial
            all_problems.sort(key=lambda x: x.path)

            for result in all_problems:
                status = "UNRECOVERABLE" if result.status in ('error', 'unreadable') else "PARTIAL"
                f.write(f"[{status}] {result.path}\n")
                if result.status == 'partial':
                    pct = 100 * result.bytes_read / result.size if result.size else 0
                    f.write(f"  Recovered: {pct:.0f}% ({format_size(result.bytes_read)} of {format_size(result.size)})\n")
                f.write(f"  Issue: {result.error_message}\n\n")

        f.write("\n" + "=" * 70 + "\n")
        f.write("END OF REPORT\n")
        f.write("=" * 70 + "\n")

    print(f"Owner report saved to: {output_file}")


def main():
    parser = argparse.ArgumentParser(
        description='Audit HFS+ filesystem integrity after ddrescue recovery'
    )
    parser.add_argument('mount_point',
                       help='Mount point of the recovered filesystem')
    parser.add_argument('--device',
                       help='Device to run fsck on (e.g., /dev/sdc2)')
    parser.add_argument('--fsck', action='store_true',
                       help='Run fsck.hfsplus before audit')
    parser.add_argument('--repair', action='store_true',
                       help='Run fsck in repair mode (use with caution!)')
    parser.add_argument('--hashes', action='store_true',
                       help='Compute MD5 hashes of all files (slower)')
    parser.add_argument('--json', default='audit_report.json',
                       help='Output JSON report file (default: audit_report.json)')
    parser.add_argument('--report', default='recovery_report.txt',
                       help='Output owner report file (default: recovery_report.txt)')

    args = parser.parse_args()

    if not os.path.isdir(args.mount_point):
        print(f"{RED}Error: {args.mount_point} is not a directory{RESET}")
        sys.exit(1)

    # Run fsck if requested
    if args.fsck:
        if not args.device:
            print(f"{RED}Error: --device required when using --fsck{RESET}")
            sys.exit(1)

        print(f"\n{CYAN}Running fsck.hfsplus on {args.device}...{RESET}")
        print(f"Mode: {'REPAIR' if args.repair else 'CHECK ONLY'}")

        returncode, output = run_fsck(args.device, args.repair)

        print(f"\n{CYAN}fsck output:{RESET}")
        print(output)
        print(f"\nfsck exit code: {returncode}")

        if returncode != 0:
            print(f"{YELLOW}Warning: fsck reported issues{RESET}")

    # Run the audit
    print(f"\n{CYAN}Starting filesystem audit...{RESET}")
    report = walk_and_audit(args.mount_point, args.hashes)

    # Print summary
    print_report(report)

    # Save reports
    save_report(report, args.json)
    generate_owner_report(report, args.report)

    # Exit code based on results
    if report.files_error or report.files_unreadable:
        sys.exit(1)
    elif report.files_partial:
        sys.exit(2)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()
