# Feb 2026 HDD Rescue

Scripts and tools used to recover data from a failing hard drive using [ddrescue](https://www.gnu.org/software/ddrescue/).

Blog post: https://trick.vanstaveren.us/wp/2026/02/21/recovering-a-failing-hfs-external-disk/

## What's here

- **hfsplus_priority.py** - Parse HFS+ allocation file to prioritize rescuing blocks that contain actual data
- **visualize.py** - Visualize ddrescue mapfile progress
- **audit_hfsplus.py** - Post-recovery filesystem integrity audit with content validation
- **compare_audits.py** - Compare audit snapshots to show recovery progress
- **ddrescue_mqtt.py** - Publish ddrescue mapfile metrics to MQTT for Home Assistant dashboards
- **power_cycle_drive.py** - Power cycle the drive via a Home Assistant-controlled relay when it locks up
- **analyze_block.py** - Examine rescued data content at the block level
- **fastest** - Fast first-pass harvest script (10GB chunks with timeouts)
- **mypass2** - Second-pass rescue with smaller chunks
- **reverse** - Reverse-direction rescue pass
- **watchdog** - Monitor ddrescue and power cycle drive on I/O errors
- **powersave.sh** - Reduce system power consumption during long rescue runs
- **priority_rescue.sh** / **priority_rescue-longround1.sh** - Generated ddrescue commands targeting unrescued HFS+ used blocks
