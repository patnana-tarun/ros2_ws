#!/bin/bash
# Copy the rover tests from the laptop to the Pi (~/rover_tests). Logs on the Pi are kept.
PI=${1:-192.168.123.2}          # mesh address; plain Wi-Fi: ./deploy_to_pi.sh 10.69.97.79
SRC=$(cd "$(dirname "$0")" && pwd)
ssh -o ConnectTimeout=8 fyp@$PI 'mkdir -p ~/rover_tests/logs' || exit 1
scp -q $SRC/*.py $SRC/*.sh $SRC/*.xml $SRC/*.service $SRC/README.txt fyp@$PI:rover_tests/ && \
ssh fyp@$PI 'chmod +x ~/rover_tests/*.py ~/rover_tests/*.sh; rm -f ~/rover_tests/deploy_to_pi.sh; ls ~/rover_tests'
