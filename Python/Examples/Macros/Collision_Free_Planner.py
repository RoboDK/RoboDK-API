# This example shows how to use the Collision Free Planner Add-in's API commands to create collision-free paths
# with a PRM map (Probabilistic Roadmap): a set of collision-free robot configurations (samples)
# connected by collision-free movements (edges).
# General format of the Collision Free Planner's commands: RDK.PluginCommand("CollisionFreePlanner", "CommandName", "Value")
#
# Command names are case-insensitive. Every command returns a string:
# the settings return "OK" when a value is given and the current value when no value is given,
# Join returns "Success" or "Failed. ...", the other commands return "Done", "OK" or the requested information,
# and an unknown command returns "Invalid input".
#
# This example uses the Comau Smart5 NJ 130-2.6 spot welding station provided in the RoboDK library:
# open "Add-in - Collision-free path - Spot Welding with Comau" in the library and load
# Welding-with-Comau-Smart5-NJ-130-2-6-PRM-v3.rdk before running it. This station already contains a PRM map.
#
# Collision Free Planner Documentation: https://robodk.com/doc/en/Collision-Avoidance.html#CollisionPRM

from robodk.robolink import *  # API to communicate with RoboDK for simulation and offline/online programming

# Any interaction with RoboDK must be done through RDK:
RDK = Robolink()

PLANNER = "CollisionFreePlanner"

# Select the robot used for the PRM calculations by name (only needed when the station has more than one robot)
# A partial name is accepted. It returns the name of the selected robot
robot_name = RDK.PluginCommand(PLANNER, "SelectRobot", "Comau Smart5 NJ 130-2.6")
print("Selected robot:", robot_name)

# Retrieve the current PRM map information in the format "Samples-Edges-Robot name"
print("PRM map:", RDK.PluginCommand(PLANNER, "Info"))

# Read the current PRM settings (call the setting without a value to get its current value):
# Samples: number of robot configurations (joint values) in the map
# Edges: number of connections between each configuration and its neighbours
# NewNodeEdges: number of connections for configurations added later with Add or Join
print("Samples:", RDK.PluginCommand(PLANNER, "Samples"))
print("Edges:", RDK.PluginCommand(PLANNER, "Edges"))
print("New node edges:", RDK.PluginCommand(PLANNER, "NewNodeEdges"))

# Show the PRM map in the 3D view: 1 to display it, 0 to hide it
RDK.PluginCommand(PLANNER, "Display", 1)

# Set the path step used for collision checking, in degrees (this is a RoboDK command, not a Collision Free Planner command)
# Smaller values check more robot positions along each movement: safer, but slower
RDK.Command("PathStepCollisionDeg", 4)

# Connect 2 targets with a collision-free path: the program CFP_HomeToAppFront is created with the path
# It returns "Success" if both targets could be connected, otherwise "Failed. ..."
status = RDK.PluginCommand(PLANNER, "Join=CFP_HomeToAppFront", "Home|AppFront")
print("Join targets:", status)

# Connect 2 programs with a collision-free path: the program CFP_AppFrontToAppRear moves
# from the end of the AppFrontPg program to the start of the AppRearPg program
status = RDK.PluginCommand(PLANNER, "Join=CFP_AppFrontToAppRear", "AppFrontPg|AppRearPg")
print("Join programs:", status)

# Add the current robot joints to the map (each new configuration is connected to NewNodeEdges samples)
# Call it in a loop to build your own map from a list of joint values
robot = RDK.Item(robot_name, ITEM_TYPE_ROBOT)
for target_name in ["Home", "AppFront", "AppRear"]:
    robot.setJoints(RDK.Item(target_name, ITEM_TYPE_TARGET).Joints())
    RDK.PluginCommand(PLANNER, "Add")  # Returns "Done"

print("PRM map after Join and Add:", RDK.PluginCommand(PLANNER, "Info"))

# Save the samples as a CSV file next to the station: one row of joint values per sample
path_station = RDK.getParam("PATH_OPENSTATION")
status = RDK.PluginCommand(PLANNER, "SaveSamples", path_station + "/PRM-Joints.csv")
print("Save samples:", status)  # Returns "Done" if it worked

# Save the map as a CSV file (matrix of size N x N, where N is the number of samples)
status = RDK.PluginCommand(PLANNER, "SaveMap", path_station + "/PRM-Map.csv")
print("Save map:", status)  # Returns "Done" if it worked

# Calculate a new PRM map with different settings
# Clear removes the configurations added with Add and Join, then Calc recalculates the map with the new settings
RDK.PluginCommand(PLANNER, "Samples", 100)
RDK.PluginCommand(PLANNER, "Edges", 10)
RDK.PluginCommand(PLANNER, "NewNodeEdges", 5)
RDK.PluginCommand(PLANNER, "Clear")
status = RDK.PluginCommand(PLANNER, "Calc")  # This can take a few minutes: it checks every movement for collisions
print("Calculate map:", status)  # Returns "Done"
print("New PRM map:", RDK.PluginCommand(PLANNER, "Info"))

# Hide the PRM map
RDK.PluginCommand(PLANNER, "Display", 0)
