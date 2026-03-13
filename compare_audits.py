#!/usr/bin/env python3
"""
Compare two audit JSON reports to show recovery progress between snapshots.
"""

import json
import sys
import argparse

# ANSI colors
RED = '\033[91m'
GREEN = '\033[92m'
YELLOW = '\033[93m'
CYAN = '\033[96m'
RESET = '\033[0m'


def format_size(bytes_val: int) -> str:
    """Format bytes into human-readable size."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if abs(bytes_val) < 1024.0:
            return f"{bytes_val:.2f} {unit}"
        bytes_val /= 1024.0
    return f"{bytes_val:.2f} PB"


def load_report(path: str) -> dict:
    """Load an audit JSON report."""
    with open(path, 'r') as f:
        return json.load(f)


def compare_reports(old: dict, new: dict):
    """Compare two audit reports and print the differences."""
    old_s = old['summary']
    new_s = new['summary']

    print(f"\n{'='*70}")
    print(f"{CYAN}RECOVERY PROGRESS COMPARISON{RESET}")
    print(f"{'='*70}")
    print(f"Old: {old['timestamp']}")
    print(f"New: {new['timestamp']}")

    # File counts
    print(f"\n{CYAN}--- File Counts ---{RESET}")
    headers = [
        ('Total files', 'total_files'),
        ('Files OK', 'files_ok'),
        ('Files partial', 'files_partial'),
        ('Files error', 'files_error'),
        ('Files unreadable', 'files_unreadable'),
    ]

    for label, key in headers:
        old_val = old_s.get(key, 0)
        new_val = new_s.get(key, 0)
        diff = new_val - old_val

        if diff > 0:
            diff_str = f"{GREEN}+{diff}{RESET}"
        elif diff < 0:
            diff_str = f"{RED}{diff}{RESET}"
        else:
            diff_str = "0"

        print(f"  {label:20s}  {old_val:>8,}  ->  {new_val:>8,}  ({diff_str})")

    # Byte counts
    print(f"\n{CYAN}--- Data Recovery ---{RESET}")
    byte_headers = [
        ('Total bytes', 'total_bytes'),
        ('Bytes OK', 'bytes_ok'),
        ('Bytes error', 'bytes_error'),
    ]

    for label, key in byte_headers:
        old_val = old_s.get(key, 0)
        new_val = new_s.get(key, 0)
        diff = new_val - old_val

        if diff > 0:
            diff_str = f"{GREEN}+{format_size(diff)}{RESET}"
        elif diff < 0:
            diff_str = f"{RED}{format_size(diff)}{RESET}"
        else:
            diff_str = "0"

        print(f"  {label:20s}  {format_size(old_val):>12s}  ->  {format_size(new_val):>12s}  ({diff_str})")

    # Recovery percentage
    old_pct = old_s.get('recovery_percentage', 0)
    new_pct = new_s.get('recovery_percentage', 0)
    pct_diff = new_pct - old_pct
    print(f"\n  {'Recovery %':20s}  {old_pct:>11.2f}%  ->  {new_pct:>11.2f}%  ({GREEN}+{pct_diff:.2f}%{RESET})")

    # Files fixed (were broken, now OK)
    old_error_paths = {e['path'] for e in old.get('errors', []) + old.get('partial', [])}
    new_error_paths = {e['path'] for e in new.get('errors', []) + new.get('partial', [])}

    fixed = old_error_paths - new_error_paths
    new_errors = new_error_paths - old_error_paths
    still_broken = old_error_paths & new_error_paths

    print(f"\n{CYAN}--- File Status Changes ---{RESET}")
    print(f"  {GREEN}Files fixed (were broken, now OK):{RESET}    {len(fixed):,}")
    print(f"  {RED}New errors (were OK, now broken):{RESET}     {len(new_errors):,}")
    print(f"  {YELLOW}Still broken:{RESET}                        {len(still_broken):,}")

    # Show fixed files (first 20)
    if fixed:
        print(f"\n{CYAN}--- Files Fixed (first 30) ---{RESET}")
        for path in sorted(fixed)[:30]:
            print(f"  {GREEN}[FIXED]{RESET} {path}")
        if len(fixed) > 30:
            print(f"  ... and {len(fixed) - 30} more")

    # Show new errors (first 20)
    if new_errors:
        print(f"\n{CYAN}--- New Errors (first 30) ---{RESET}")
        for path in sorted(new_errors)[:30]:
            print(f"  {RED}[NEW ERROR]{RESET} {path}")
        if len(new_errors) > 30:
            print(f"  ... and {len(new_errors) - 30} more")

    # Show still broken (first 20)
    if still_broken:
        print(f"\n{CYAN}--- Still Broken (first 30) ---{RESET}")
        for path in sorted(still_broken)[:30]:
            # Check if partial recovery improved
            old_entry = next((e for e in old.get('partial', []) if e['path'] == path), None)
            new_entry = next((e for e in new.get('partial', []) if e['path'] == path), None)

            if old_entry and new_entry:
                old_read = old_entry.get('bytes_read', 0)
                new_read = new_entry.get('bytes_read', 0)
                total = new_entry.get('size', 1)
                if new_read > old_read:
                    print(f"  {YELLOW}[IMPROVED]{RESET} {path}")
                    print(f"             {format_size(old_read)} -> {format_size(new_read)} / {format_size(total)}")
                else:
                    print(f"  {RED}[NO CHANGE]{RESET} {path}")
            else:
                print(f"  {RED}[BROKEN]{RESET} {path}")

        if len(still_broken) > 30:
            print(f"  ... and {len(still_broken) - 30} more")

    # By extension comparison
    old_ext = old.get('by_extension', {})
    new_ext = new.get('by_extension', {})

    all_exts = set(list(old_ext.keys()) + list(new_ext.keys()))
    ext_improvements = []

    for ext in all_exts:
        old_errors = old_ext.get(ext, {}).get('error', 0)
        new_errors_count = new_ext.get(ext, {}).get('error', 0)
        if old_errors > new_errors_count:
            ext_improvements.append((ext, old_errors, new_errors_count, old_errors - new_errors_count))

    if ext_improvements:
        ext_improvements.sort(key=lambda x: -x[3])
        print(f"\n{CYAN}--- Improvements by File Type ---{RESET}")
        for ext, old_err, new_err, diff in ext_improvements[:15]:
            print(f"  {ext}: {old_err} errors -> {new_err} errors ({GREEN}-{diff}{RESET})")

    print(f"\n{'='*70}")


def main():
    parser = argparse.ArgumentParser(
        description='Compare two audit JSON reports to show recovery progress'
    )
    parser.add_argument('old_report', help='Path to older audit JSON report')
    parser.add_argument('new_report', help='Path to newer audit JSON report')

    args = parser.parse_args()

    try:
        old = load_report(args.old_report)
        new = load_report(args.new_report)
    except Exception as e:
        print(f"{RED}Error loading reports: {e}{RESET}")
        sys.exit(1)

    compare_reports(old, new)


if __name__ == "__main__":
    main()
