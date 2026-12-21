#!/bin/bash
# Install / remove the rover supervisor as a systemd service (Pi). Run ON THE PI:
#   ~/rover_tests/install_supervisor.sh            install + enable at boot + start now
#   ~/rover_tests/install_supervisor.sh --remove   stop + disable + remove
HERE=$(cd "$(dirname "$0")" && pwd); U=/etc/systemd/system/rover-supervisor.service
if [ "$1" = "--remove" ]; then
  sudo systemctl disable --now rover-supervisor.service; sudo rm -f $U; sudo systemctl daemon-reload
  echo "removed"; exit 0
fi
sudo cp $HERE/rover-supervisor.service $U && sudo systemctl daemon-reload && \
  sudo systemctl enable rover-supervisor.service && sudo systemctl restart rover-supervisor.service
sleep 6; systemctl --no-pager --lines=0 status rover-supervisor.service | head -4; tail -3 $HERE/logs/supervisor.log
