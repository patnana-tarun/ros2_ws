#!/bin/bash
# Hand driving with the Pi-only ROS env. From the laptop: ssh -t fyp@<pi> ~/rover_tests/drive_keys.sh (mesh: fyp@192.168.123.2, or mesh_drive.sh)
HERE=$(cd "$(dirname "$0")" && pwd); source $HERE/env.sh >/dev/null 2>&1
exec python3 $HERE/drive_keys.py "$@"
