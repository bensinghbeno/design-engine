#!/bin/bash
set -e
ARM="$(cd "$(dirname "$0")" && pwd)"
if [[ ! -r /opt/ros/noetic/setup.bash ]]; then
	if ! command -v docker >/dev/null || [[ -e /.dockerenv ]]; then
		echo 'Rig 2 needs ROS Noetic with gazebo_ros, or Docker on the host.' >&2
		exit 1
	fi
	# Match the host name so Xlib can find its local Xauthority cookie.
	args=(--rm --init --network host --hostname "$(hostname)" --user "$(id -u):$(id -g)"
				-e HOME=/tmp -e ROS_HOME=/tmp/.ros -v "$ARM:/rig2:ro")
	[[ ! -t 0 || ! -t 1 ]] || args+=(-it)
	if [[ " $* " != *' gui:=false '* ]]; then
		auth=${XAUTHORITY:-$HOME/.Xauthority}
		if [[ -z ${DISPLAY:-} || ! -r $auth ]]; then
			echo 'No authenticated X11 display. Launch with gui:=false for headless Gazebo.' >&2
			exit 1
		fi
		args+=(-e DISPLAY -e XAUTHORITY=/tmp/rig2.xauth -e QT_X11_NO_MITSHM=1
					 -e LIBGL_ALWAYS_SOFTWARE=1 -v /tmp/.X11-unix:/tmp/.X11-unix:ro -v "$auth:/tmp/rig2.xauth:ro")
	fi
	echo 'Native ROS Noetic not found; starting Gazebo in Docker (first run downloads the image).' >&2
	exec docker run "${args[@]}" osrf/ros:noetic-desktop-full bash /rig2/7-launch-rig2.sh "$@"
fi
export PATH=/usr/bin:/usr/local/bin:$PATH
export PYTHONPATH=/opt/ros/noetic/lib/python3/dist-packages:/usr/lib/python3/dist-packages
export PYTHONNOUSERSITE=1
source /opt/ros/noetic/setup.bash
export ROS_PACKAGE_PATH="$ARM:${ROS_PACKAGE_PATH:-}"
exec roslaunch "$ARM/launch/rig2.launch" "$@"