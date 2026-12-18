"""
Autonomous exploration on the REAL rover, everything on the Raspberry Pi:
robot drivers (explorer_bringup robot.launch.py: ESP32 bridge, EKF, X2 LiDAR, robot_state_publisher)
+ SLAM Toolbox + Nav2 + the frontier/TAD exploration nodes.

    ros2 launch explorer_exploration real_explore.launch.py esp_port:=/dev/serial/by-path/... \
        lidar_port:=/dev/serial/by-path/...
    (Pi: ~/rover_tests/explore_start.sh  |  stop + save the map: ~/rover_tests/explore_stop.sh NAME)

Differences from bringup.launch.py sim:=false, all for the Pi 4's CPU (2026-12-17 bench: the plain
bringup with Nav2 as ~12 processes reached 0 of 22 goals at ~100 % CPU; this layout explored):
- Nav2 runs as ONE process (component container) with only the servers the explorer's BT uses:
  controller, planner, behavior (BackUp/Spin/Wait), bt_navigator, velocity_smoother,
  collision_monitor. No smoother, route, waypoint_follower or docking server.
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
NAV_NODES = ['controller_server', 'planner_server', 'behavior_server', 'velocity_smoother',
             'collision_monitor', 'bt_navigator']


def generate_launch_description():
    params = RewrittenYaml(
        source_file=LaunchConfiguration('params_file'),
        param_rewrites={'default_nav_to_pose_bt_xml': PathJoinSubstitution(
            [PKG, 'behavior_trees', 'explore_nav_to_pose.xml']),
            'vx_min': LaunchConfiguration('vx_min')},
        convert_types=True)

    def comp(pkg, plugin, name, remap=()):
        return ComposableNode(package=pkg, plugin=plugin, name=name, parameters=[params, REAL],
                              remappings=TF + list(remap))

    def manager(name, nodes):
        return ComposableNode(package='nav2_lifecycle_manager',
                              plugin='nav2_lifecycle_manager::LifecycleManager', name=name,
                              parameters=[{'use_sim_time': False, 'autostart': False,
                                           'node_names': nodes}])

    nav2 = ComposableNodeContainer(
        name='nav2_container', namespace='', package='rclcpp_components',
        executable='component_container_isolated', output='screen',
        parameters=[params, REAL, {'autostart': False}],
        composable_node_descriptions=[
            comp('nav2_controller', 'nav2_controller::ControllerServer', 'controller_server',
                 [('cmd_vel', 'cmd_vel_nav')]),
            comp('nav2_planner', 'nav2_planner::PlannerServer', 'planner_server'),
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
            PKG, 'config', 'nav2_params.yaml'), description='Nav2 + SLAM Toolbox parameters'),
        # The ESP32 resets and calibrates its gyro (~10-15 s, rover still) and the X2 starts
        # after that, so Nav2 comes up later than in the sim (8 s).
        DeclareLaunchArgument('startup_delay', default_value='20.0'),
        DeclareLaunchArgument('scoring_mode', default_value='tad', description="'tad' or 'nearest'"),
        DeclareLaunchArgument('selection_mode', default_value='dfs', description="'dfs' or 'global'"),
        # Frontier choice for a rover that turns badly (values from tunnel_reverse.launch.py, the
        # sim's best): prefer frontiers ahead, goals 2 cells inside known space (not on the unknown
        # edge, where the controller stops short), drop a goal once its frontier is seen, plan
        # before sending, give up after 30 s without 0.3 m of motion (0.5 rad of turn counts).
        # MPPI reverse speed (m/s, the sim's -0.1). 2026-12-18: forward only (0.0) was WORSE on the rover
        # (run 4: 0 of 5 goals; MPPI turned in place at ~0.03 rad/s, which the drive cannot do) than
        # reversing allowed (run 3: 2 goals), although every run-3 FAULT came from slow reversing arcs.
        DeclareLaunchArgument('vx_min', default_value='-0.1'),
        DeclareLaunchArgument('heading_weight', default_value='1.0'),
        DeclareLaunchArgument('unknown_margin', default_value='2'),
        DeclareLaunchArgument('explored_cancel', default_value='true'),
        DeclareLaunchArgument('precheck_path', default_value='true'),
        DeclareLaunchArgument('stall_timeout', default_value='30.0'),
        DeclareLaunchArgument('stall_angle', default_value='0.5'),

        # esp_port and lidar_port pass through
        IncludeLaunchDescription(PythonLaunchDescriptionSource(
            os.path.join(BRINGUP, 'launch', 'robot.launch.py'))),

        Node(package='slam_toolbox', executable='sync_slam_toolbox_node', name='slam_toolbox',
             output='screen',
             parameters=[params, {'use_sim_time': False, 'use_lifecycle_manager': True,
                                  'transform_publish_period': 0.05}]),
        nav2,
        Node(package='explorer_exploration', executable='lifecycle_startup',
             name='lifecycle_startup', output='screen',
             parameters=[{'delay': ParameterValue(LaunchConfiguration('startup_delay'),
                                                  value_type=float)}]),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(PKG, 'launch', 'explore.launch.py')),
            launch_arguments={'use_sim_time': 'false',
                              'scoring_mode': LaunchConfiguration('scoring_mode'),
                              'selection_mode': LaunchConfiguration('selection_mode'),
                              **{k: LaunchConfiguration(k) for k in (
                                  'heading_weight', 'unknown_margin', 'explored_cancel',
                                  'precheck_path', 'stall_timeout', 'stall_angle')}}.items()),
    ])
