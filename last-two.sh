#!/bin/bash
# Auto-generated ddrescue commands for unrescued HFS+ used blocks
# Source: /dev/sdb
# Target: /dev/sdc
# Total ranges: 5338
# Total unrescued used data: 194.49 GB

# Function to check disk health and power cycle if needed
check_disk_and_power_cycle() {
  local START_POS=$1
  echo "Checking disk I/O status..."
  IO_ERROR=0
  
  # Test 1: Try to read 4K from current position
  SKIP_BLOCKS=$((START_POS / 4096))
  if ! dd if=/dev/sdb bs=4096 count=1 skip=$SKIP_BLOCKS of=/dev/null 2>/dev/null; then
    echo "dd test failed at position $START_POS - disk has I/O errors"
    IO_ERROR=1
  fi
  
  # Test 2: Try to get disk size
  if ! blockdev --getsize64 /dev/sdb >/dev/null 2>&1; then
    echo "blockdev test failed - disk has I/O errors"
    IO_ERROR=1
  fi
  
  if [ $IO_ERROR -eq 1 ]; then
    echo "I/O errors detected - power cycling drive..."
    python3 /home/trick/hddrescue/power_cycle_drive.py
  else
    echo "No I/O errors detected"
  fi
}

echo "=== Range 2657/5338: 1002.69 GB + 133.60 MB (1.77 MB unrescued) ==="
ddrescue -f -r1 -i 1076628022272 -s 140091392 /dev/sdb /dev/sdc /root/rescue.log
check_disk_and_power_cycle 1076628022272
sleep 2

echo "=== Range 4865/5338: 1.15 TB + 115.43 MB (115.43 MB unrescued) ==="
ddrescue -f -r1 -i 1268030399488 -s 121032704 /dev/sdb /dev/sdc /root/rescue.log
check_disk_and_power_cycle 1268030399488
sleep 2
