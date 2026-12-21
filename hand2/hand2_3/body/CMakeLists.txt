cmake_minimum_required(VERSION 3.10)
project(wuji_hand2_3_description)

find_package(ament_cmake REQUIRED)

# Install all three appearances for both hands, including USD layers and textures.
# ROS mesh URIs use package://wuji_hand2_3_description/meshes/.
install(
    DIRECTORY meshes mjcf urdf usd
    DESTINATION share/${PROJECT_NAME}
)

ament_package()
