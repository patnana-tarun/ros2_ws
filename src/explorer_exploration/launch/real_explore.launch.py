"""
Autonomous exploration on the REAL rover, everything on the Raspberry Pi:
robot drivers (explorer_bringup robot.launch.py: ESP32 bridge, EKF, X2 LiDAR, robot_state_publisher)
+ SLAM Toolbox + Nav2 + the frontier/TAD exploration nodes.

    ros2 launch explorer_exploration real_explore.launch.py esp_port:=/dev/serial/by-path/... \
        lidar_port:=/dev/serial/by-path/...
    (Pi: ~/rover_tests/explore_start.sh  |  stop + save the map: ~/rover_tests/explore_stop.sh NAME)

Algorithms = the finalized sim set-up, tunnel_reverse.launch.py (docs/Comparisons.md #1-14):
SLAM Toolbox, EKF (wheels + gyro, 30 Hz), TAD frontiers with DFS selection + shadow filter,
NavFn on the explored map, simple_smoother, rotation shim + MPPI forward (FollowPath) and MPPI
reverse in tunnels (FollowPathReverse) picked by drive_mode_switcher, BackUp-first recovery,
1 m retrace when stuck in a tunnel. Same parameter file and behaviour tree as the sim.
Rover-only changes: controller 10 Hz (the Pi missed 15 Hz in every run; model_dt 0.1 x 30 steps
keeps the 3 s horizon) and planner robot_radius 0.17 m instead of 0.22 (narrower real gaps).
SLAM min_pass_through 1 instead of 2 (240-bin X2 scans: start-up stall, 2026-12-27). The skid-steer limits (no slow pivots, minimum
side speed, dead-encoder odometry) are handled below Nav2 in esp32_bridge.

Differences from bringup.launch.py sim:=false, all for the Pi 4's CPU (2026-12-17 bench: the plain
bringup with Nav2 as ~12 processes reached 0 of 22 goals at ~100 % CPU; this layout explored):
- Nav2 runs as ONE process (component container) with only the servers the explorer's BT uses:
  controller, planner, smoother (SmoothPath), behavior (BackUp/Spin/Wait), bt_navigator,
  velocity_smoother, collision_monitor. No route, waypoint_follower or docking server.
  map_saver and both lifecycle managers are in the same container.
  (bringup.launch.py avoids composition because load_node can miss the container in
  discovery-server mode; the Pi's local / static-peer modes have no discovery server.)
- SLAM's map -> odom at 20 Hz instead of 50 Hz: /tf is the main CPU cost of the Python nodes.
- No RViz on the Pi; watch from the laptop over Wi-Fi (tools/rover_pi/laptop_wifi_env.sh).
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import ComposableNodeContainer, Node
from launch_ros.descriptions import ComposableNode
from launch_ros.parameter_descriptions import ParameterValue
from nav2_common.launch import RewrittenYaml

PKG = get_package_share_directory('explorer_exploration')
BRINGUP = get_package_share_directory('explorer_bringup')
REAL = {'use_sim_time': False}
TF = [('/tf', 'tf'), ('/tf_static', 'tf_static')]
NAV_NODES = ['controller_server', 'planner_server', 'smoother_server', 'behavior_server',
             'velocity_smoother', 'collision_monitor', 'bt_navigator']


def generate_launch_description():
    params = RewrittenYaml(
        source_file=LaunchConfiguration('params_file'),
        param_rewrites={'default_nav_to_pose_bt_xml': PathJoinSubstitution(
            [PKG, 'behavior_trees', LaunchConfiguration('bt_xml')]),
            # Pi 4 at ~100 % CPU missed the 15 Hz control loop in every run (2026-12-18):
            # 10 Hz, both MPPI controllers keep the same ~3 s horizon (0.1 s x 30).
            'controller_frequency': '10.0', 'model_dt': '0.1', 'time_steps': '30',
            # Planner robot radius 0.22 -> 0.17 m (user's decision 2026-12-19): rooms on the rover
            # have gaps of 0.35-0.45 m that the sim cave (>= 1.2 m passages) never had; with 0.22 the
            # planner refused every frontier behind them (runs 10, 12-14, 16). The local costmap keeps
            # the real 0.32 x 0.22 m footprint for the controller.
            'robot_radius': '0.17'},
        convert_types=True)

    def comp(pkg, plugin, name, remap=()):
        return ComposableNode(package=pkg, plugin=plugin, name=name, parameters=[params, REAL],
                              remappings=TF + list(remap))

    def manager(name, nodes):
        return ComposableNode(package='nav2_lifecycle_manager',
                              plugin='nav2_lifecycle_manager::LifecycleManager', name=name,
                              parameters=[{'use_sim_time': False, 'autostart': False,
                                           'node_names': nodes,
                                           # 4 s default: slam_toolbox (its own process) is found through the
                                           # Pi's discovery server; at start-up that took > 4 s twice on
                                           # 2026-12-27 -> "unable to be reached by bond", SLAM never active
                                           'bond_timeout': 15.0}])

    nav2 = ComposableNodeContainer(
        name='nav2_container', namespace='', package='rclcpp_components',
        executable='component_container_isolated', output='screen',
        parameters=[params, REAL, {'autostart': False}],
        composable_node_descriptions=[
            comp('nav2_controller', 'nav2_controller::ControllerServer', 'controller_server',
                 [('cmd_vel', 'cmd_vel_nav')]),
            comp('nav2_planner', 'nav2_planner::PlannerServer', 'planner_server'),
            comp('nav2_smoother', 'nav2_smoother::SmootherServer', 'smoother_server'),
            comp('nav2_behaviors', 'behavior_server::BehaviorServer', 'behavior_server',
                 [('cmd_vel', 'cmd_vel_nav')]),
            comp('nav2_bt_navigator', 'nav2_bt_navigator::BtNavigator', 'bt_navigator'),
            comp('nav2_velocity_smoother', 'nav2_velocity_smoother::VelocitySmoother',
                 'velocity_smoother', [('cmd_vel', 'cmd_vel_nav')]),
            # cmd_vel_smoothed -> collision_monitor -> /cmd_vel -> esp32_bridge
            comp('nav2_collision_monitor', 'nav2_collision_monitor::CollisionMonitor',
                 'collision_monitor'),
            comp('nav2_map_server', 'nav2_map_server::MapSaver', 'map_saver'),
            manager('lifecycle_manager_navigation', NAV_NODES),
            manager('lifecycle_manager_slam', ['slam_toolbox', 'map_saver']),
        ])

    return LaunchDescription([
        DeclareLaunchArgument('esp_port', default_value='/dev/ttyUSB0'),
        DeclareLaunchArgument('lidar_port', default_value='/dev/ttyUSB1'),
        DeclareLaunchArgument('params_file', default_value=os.path.join(
            PKG, 'config', 'nav2_params_tunnel_reverse.yaml'),
            description='Nav2 + SLAM Toolbox parameters (the finalized sim set-up)'),
        DeclareLaunchArgument('bt_xml', default_value='explore_nav_to_pose_demo.xml'),
        DeclareLaunchArgument('tunnel_width', default_value='1.2',
                              description='passage narrower than this (m) = tunnel: reverse allowed'),
        DeclareLaunchArgument('open_width', default_value='1.8',
                              description='passage wider than this (m) = open space: forward driving'),
        # The ESP32 resets and calibrates its gyro (~10-15 s, rover still) and the X2 starts
        # after that, so Nav2 comes up later than in the sim (8 s).
        DeclareLaunchArgument('startup_delay', default_value='20.0'),
        DeclareLaunchArgument('scoring_mode', default_value='tad', description="'tad' or 'nearest'"),
        DeclareLaunchArgument('selection_mode', default_value='dfs', description="'dfs' or 'global'"),
        # Explorer settings = tunnel_reverse.launch.py (nav-speed, e547cf2): prefer frontiers ahead,
        # goals 2 cells inside known space, drop a goal once its frontier is seen, plan before
        # sending, plan through explored space only, give up after 30 s without 0.3 m of motion
        # (0.5 rad of turn counts), stuck in a tunnel -> back out 1 m along the own track.
        DeclareLaunchArgument('heading_weight', default_value='1.0'),
        DeclareLaunchArgument('unknown_margin', default_value='2'),
        DeclareLaunchArgument('explored_cancel', default_value='true'),
        DeclareLaunchArgument('precheck_path', default_value='true'),
        DeclareLaunchArgument('stall_timeout', default_value='30.0'),
        DeclareLaunchArgument('stall_angle', default_value='0.5'),
        DeclareLaunchArgument('publish_explored_map', default_value='true'),
        DeclareLaunchArgument('retrace_distance', default_value='1.0'),
        DeclareLaunchArgument('retrace_controller', default_value='FollowPathReverse'),

        # esp_port and lidar_port pass through
        IncludeLaunchDescription(PythonLaunchDescriptionSource(
            os.path.join(BRINGUP, 'launch', 'robot.launch.py'))),

        Node(package='slam_toolbox', executable='sync_slam_toolbox_node', name='slam_toolbox',
             output='screen',
             parameters=[params, {'use_sim_time': False, 'use_lifecycle_manager': True,
                                  'transform_publish_period': 0.05,
                                  # X2 at 240 bins: with 2 hits per cell one scan cleared only ~1 m2,
                                  # the only frontier sat 0.2-0.4 m away (inside the goal tolerance)
                                  # and the rover never left the start (2026-12-27). 1 hit: 4-5
                                  # frontiers 0.4-0.8 m away (23 Dec test). Rover only; sim keeps 2.
                                  'min_pass_through': 1}]),
        nav2,
        Node(package='explorer_exploration', executable='lifecycle_startup',
             name='lifecycle_startup', output='screen',
             parameters=[{'delay': ParameterValue(LaunchConfiguration('startup_delay'),
                                                  value_type=float),
                          # SLAM first, then Nav2; a failed STARTUP is RESET and retried (2026-12-27)
                          'sequential': True, 'retries': 2}]),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(PKG, 'launch', 'explore.launch.py')),
            launch_arguments={'use_sim_time': 'false',
                              'scoring_mode': LaunchConfiguration('scoring_mode'),
                              'selection_mode': LaunchConfiguration('selection_mode'),
                              **{k: LaunchConfiguration(k) for k in (
                                  'heading_weight', 'unknown_margin', 'explored_cancel',
                                  'precheck_path', 'stall_timeout', 'stall_angle',
                                  'publish_explored_map', 'retrace_distance',
                                  'retrace_controller')}}.items()),
        # tunnel (< 1.2 m) -> FollowPathReverse, open (> 1.8 m) -> FollowPath, via /controller_selector
        Node(package='explorer_exploration', executable='drive_mode_switcher',
             name='drive_mode_switcher', output='screen',
             parameters=[{'use_sim_time': False,
                          'tunnel_width': ParameterValue(LaunchConfiguration('tunnel_width'),
                                                         value_type=float),
                          'open_width': ParameterValue(LaunchConfiguration('open_width'),
                                                       value_type=float)}]),
    ])
