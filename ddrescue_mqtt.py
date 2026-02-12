#!/usr/bin/env python3
"""
Parse ddrescuelog output and publish metrics to MQTT with Home Assistant discovery.
"""

import subprocess
import sys
import re
import json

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
MQTT_BASE_TOPIC = "ddrescue"
MQTT_DISCOVERY_PREFIX = "homeassistant"

# ANSI colors
RED = '\033[91m'
GREEN = '\033[92m'
YELLOW = '\033[93m'
CYAN = '\033[96m'
RESET = '\033[0m'


def parse_size(size_str: str) -> int:
    """Parse size string like '828673 MB' or '1171 GB' to bytes."""
    size_str = size_str.strip()
    match = re.match(r'([\d.]+)\s*([KMGTP]?B?)', size_str, re.IGNORECASE)
    if not match:
        return 0

    value = float(match.group(1))
    unit = match.group(2).upper()

    multipliers = {
        '': 1,
        'B': 1,
        'K': 1024,
        'KB': 1024,
        'M': 1024**2,
        'MB': 1024**2,
        'G': 1024**3,
        'GB': 1024**3,
        'T': 1024**4,
        'TB': 1024**4,
        'P': 1024**5,
        'PB': 1024**5,
    }

    return int(value * multipliers.get(unit, 1))


def parse_ddrescuelog(mapfile: str) -> dict:
    """Run ddrescuelog and parse output."""
    try:
        result = subprocess.run(
            ['ddrescuelog', '-t', mapfile],
            capture_output=True,
            text=True,
            timeout=30
        )
        output = result.stdout + result.stderr
    except FileNotFoundError:
        print(f"{RED}Error: ddrescuelog not found{RESET}")
        return {}
    except Exception as e:
        print(f"{RED}Error running ddrescuelog: {e}{RESET}")
        return {}

    metrics = {}

    # Parse current position and status
    # "current pos:   40340 MB,  current status: finished"
    match = re.search(r'current pos:\s*([\d.]+\s*\w+)', output)
    if match:
        metrics['current_pos'] = parse_size(match.group(1))

    match = re.search(r'current status:\s*(\w+)', output)
    if match:
        metrics['current_status'] = match.group(1)

    # Parse mapfile extent
    # "mapfile extent:    2000 GB,  in    669 area(s)"
    match = re.search(r'mapfile extent:\s*([\d.]+\s*\w+)', output)
    if match:
        metrics['total_size'] = parse_size(match.group(1))

    # Parse each status type
    # "     non-tried:        0 B,  in      0 area(s)  (  0%)"
    # "       rescued:  828673 MB,  in    171 area(s)  ( 41.43%)"
    patterns = [
        ('non_tried', r'non-tried:\s*([\d.]+\s*\w+).*?in\s+(\d+)\s+area.*?\(\s*([\d.]+)%'),
        ('rescued', r'rescued:\s*([\d.]+\s*\w+).*?in\s+(\d+)\s+area.*?\(\s*([\d.]+)%'),
        ('non_trimmed', r'non-trimmed:\s*([\d.]+\s*\w+).*?in\s+(\d+)\s+area.*?\(\s*([\d.]+)%'),
        ('non_scraped', r'non-scraped:\s*([\d.]+\s*\w+).*?in\s+(\d+)\s+area.*?\(\s*([\d.]+)%'),
        ('bad_sector', r'bad-sector:\s*([\d.]+\s*\w+).*?in\s+(\d+)\s+area.*?\(\s*([\d.]+)%'),
    ]

    for name, pattern in patterns:
        match = re.search(pattern, output)
        if match:
            metrics[f'{name}_bytes'] = parse_size(match.group(1))
            metrics[f'{name}_areas'] = int(match.group(2))
            metrics[f'{name}_pct'] = float(match.group(3))

    return metrics


def format_size(bytes_val: int) -> str:
    """Format bytes into human-readable size."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if bytes_val < 1024.0:
            return f"{bytes_val:.2f} {unit}"
        bytes_val /= 1024.0
    return f"{bytes_val:.2f} PB"


def publish_mqtt(metrics: dict):
    """Publish metrics to MQTT with Home Assistant discovery."""
    if not MQTT_AVAILABLE:
        print(f"{YELLOW}MQTT not available (pip install paho-mqtt){RESET}")
        return False

    if not metrics:
        print(f"{RED}No metrics to publish{RESET}")
        return False

    try:
        client = mqtt.Client(client_id="ddrescue_metrics")
        client.username_pw_set(MQTT_USER, MQTT_PASS)
        client.connect(MQTT_HOST, MQTT_PORT, 60)

        # Define sensors
        sensors = [
            {
                "id": "total_size",
                "name": "DDRescue Total Size",
                "value": metrics.get('total_size', 0),
                "unit": "B",
                "device_class": "data_size",
                "icon": "mdi:harddisk",
            },
            {
                "id": "rescued_bytes",
                "name": "DDRescue Rescued",
                "value": metrics.get('rescued_bytes', 0),
                "unit": "B",
                "device_class": "data_size",
                "icon": "mdi:check-circle",
            },
            {
                "id": "rescued_pct",
                "name": "DDRescue Rescued Percent",
                "value": metrics.get('rescued_pct', 0),
                "unit": "%",
                "icon": "mdi:percent",
            },
            {
                "id": "non_tried_bytes",
                "name": "DDRescue Non-Tried",
                "value": metrics.get('non_tried_bytes', 0),
                "unit": "B",
                "device_class": "data_size",
                "icon": "mdi:help-circle-outline",
            },
            {
                "id": "non_scraped_bytes",
                "name": "DDRescue Non-Scraped",
                "value": metrics.get('non_scraped_bytes', 0),
                "unit": "B",
                "device_class": "data_size",
                "icon": "mdi:alert-circle-outline",
            },
            {
                "id": "bad_sector_bytes",
                "name": "DDRescue Bad Sectors",
                "value": metrics.get('bad_sector_bytes', 0),
                "unit": "B",
                "device_class": "data_size",
                "icon": "mdi:close-circle",
            },
            {
                "id": "current_pos",
                "name": "DDRescue Current Position",
                "value": metrics.get('current_pos', 0),
                "unit": "B",
                "device_class": "data_size",
                "icon": "mdi:map-marker",
            },
            {
                "id": "rescued_areas",
                "name": "DDRescue Rescued Areas",
                "value": metrics.get('rescued_areas', 0),
                "unit": "areas",
                "icon": "mdi:checkbox-multiple-marked",
            },
            {
                "id": "bad_sector_areas",
                "name": "DDRescue Bad Sector Areas",
                "value": metrics.get('bad_sector_areas', 0),
                "unit": "areas",
                "icon": "mdi:checkbox-multiple-blank",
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
                "unique_id": f"ddrescue_{sensor['id']}",
                "icon": sensor["icon"],
                "unit_of_measurement": sensor["unit"],
                "device": {
                    "identifiers": ["ddrescue_recovery"],
                    "name": "DDRescue",
                    "model": "ddrescue disk recovery",
                    "manufacturer": "GNU",
                },
            }

            if "device_class" in sensor:
                discovery_payload["device_class"] = sensor["device_class"]

            # Publish discovery config (retained)
            client.publish(discovery_topic, json.dumps(discovery_payload), retain=True)

            # Publish state value
            client.publish(state_topic, sensor["value"], retain=True)

        client.disconnect()
        print(f"{GREEN}Published {len(sensors)} metrics to MQTT{RESET}")
        return True

    except Exception as e:
        print(f"{RED}MQTT publish failed: {e}{RESET}")
        return False


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description='Publish ddrescuelog metrics to MQTT'
    )
    parser.add_argument('mapfile', nargs='?', default='rescue.log',
                       help='ddrescue mapfile (default: rescue.log)')
    parser.add_argument('--print-only', action='store_true',
                       help='Only print metrics, do not publish to MQTT')

    args = parser.parse_args()

    print(f"{CYAN}Parsing ddrescuelog output for {args.mapfile}...{RESET}")
    metrics = parse_ddrescuelog(args.mapfile)

    if not metrics:
        print(f"{RED}Failed to parse ddrescuelog output{RESET}")
        sys.exit(1)

    # Print summary
    print(f"\n{GREEN}Metrics:{RESET}")
    print(f"  Total size:    {format_size(metrics.get('total_size', 0))}")
    print(f"  Rescued:       {format_size(metrics.get('rescued_bytes', 0))} ({metrics.get('rescued_pct', 0):.2f}%)")
    print(f"  Non-tried:     {format_size(metrics.get('non_tried_bytes', 0))} ({metrics.get('non_tried_pct', 0):.2f}%)")
    print(f"  Non-scraped:   {format_size(metrics.get('non_scraped_bytes', 0))} ({metrics.get('non_scraped_pct', 0):.2f}%)")
    print(f"  Bad sectors:   {format_size(metrics.get('bad_sector_bytes', 0))} ({metrics.get('bad_sector_pct', 0):.2f}%)")
    print(f"  Current pos:   {format_size(metrics.get('current_pos', 0))}")

    if args.print_only:
        print(f"\n{YELLOW}Print-only mode - not publishing to MQTT{RESET}")
    else:
        print()
        publish_mqtt(metrics)


if __name__ == "__main__":
    main()
