# This example shows how to use the Animation Add-in's API commands to control the animations of a model,
# to let the model choose its animation automatically while it moves, to save a model as a GLB file
# and to load a model from a file
# General format of the Animation Add-in's commands: RDK.PluginCommand("Animation Plugin", "CommandName", "Model|Animation|Value")
#
# Model is the name of the animated model in the station tree.
# Animation is the name of an animation (as returned by the List command) or its index in that list, starting at 0.
# Model names, animation names and command names are case-insensitive.
#
# Two commands work with files: Save takes "Model|File" and Load takes "File|Model" (the model name is optional).
# SetMotion takes "Model|Auto|On" (or Off) and "Model|Motion type|Animation|Speed" (the speed is optional).
# Play and Stop turn the automatic mode off, so the animation you chose stays; SetMotion "Model|Auto|On" turns it back on.
#
# Every command returns a string: "OK..." or "LIST: ..." on success, and "ERROR: ..." when the command failed
# (for example "ERROR: Model not found" or "ERROR: Animation index/name not found").
#
# This example uses the human model provided with the Add-in: select Utilities - Add Human Model before running it.
# Animation Add-in Documentation: https://robodk.com/doc/en/Addin-Animation.html

from robodk.robolink import *  # API to communicate with RoboDK for simulation and offline/online programming
import json
import math
import os
import tempfile
import time

# Any interaction with RoboDK must be done through RDK:
RDK = Robolink()

ANIMATION_ADDIN = "Animation Plugin"
MODEL = "Human"


def get_value(result):
    """Return the value between quotes in a result such as "OK: Duration '9966.67'" """
    return result[result.index("'") + 1:-1]


# Get the list of animations of the model, separated by the pipe character (|)
# For example: "LIST: Getting sit|Getting up|Idle|..."
result = RDK.PluginCommand(ANIMATION_ADDIN, "List", MODEL)
if result.startswith("ERROR"):
    # "ERROR: Model not found" means there is no animated model with this name in the station
    RDK.ShowMessage("Animation Add-in: " + result + "<br>Select Utilities - Add Human Model and run this example again.", False)
    quit()

animations = result[len("LIST: "):].split("|")
print("Animations of %s:" % MODEL)
for index, name in enumerate(animations):
    print("  %i: %s" % (index, name))

# Animations play at the simulation speed: RoboDK simulates 5 times faster than real time by default,
# so an animation also plays 5 times faster. Simulate in real time, so the waits of this example match
# the animations (the simulation speed is restored at the end)
simulation_speed = RDK.SimulationSpeed()
RDK.setSimulationSpeed(1)

# Play an animation by name. The name must match an entry of the list (case-insensitive)
result = RDK.PluginCommand(ANIMATION_ADDIN, "Play", MODEL + "|Getting sit")
print("Play:", result)  # "OK: Playing 'Getting sit'"
time.sleep(5)

# Play an animation by its index in the list (0 is the first animation)
result = RDK.PluginCommand(ANIMATION_ADDIN, "Play", MODEL + "|3")
print("Play:", result)  # "OK: Playing 'Getting up'"
time.sleep(5.2)

# Stop the animation that is playing on the model (no animation name is needed)
result = RDK.PluginCommand(ANIMATION_ADDIN, "Stop", MODEL)
print("Stop:", result)  # "OK"
time.sleep(3)

# Get the duration of an animation, in ticks, and the number of ticks per second
# The animation lasts Duration / Ticks Per Second seconds
# Use them to play a sequence, each animation for exactly its own length:
# 5 is 'Picking an "invisible box" from floor' and 0 is 'Dropping an "invisible box" on the conveyor'
for animation in ["5", "0"]:
    result = RDK.PluginCommand(ANIMATION_ADDIN, "GetDuration", MODEL + "|" + animation)
    print("GetDuration:", result)  # "OK: Duration '<ticks>'"
    duration = float(get_value(result))

    result = RDK.PluginCommand(ANIMATION_ADDIN, "GetTicksPerSecond", MODEL + "|" + animation)
    print("GetTicksPerSecond:", result)  # "OK: Ticks Per Second '<ticks per second>'"
    ticks_per_second = float(get_value(result))

    result = RDK.PluginCommand(ANIMATION_ADDIN, "Play", MODEL + "|" + animation)
    print("Play:", result, "for %.2f seconds" % (duration / ticks_per_second))
    time.sleep(duration / ticks_per_second)

RDK.PluginCommand(ANIMATION_ADDIN, "Stop", MODEL)
time.sleep(2)

# Play an animation at normal speed, then twice as fast by doubling its ticks per second
# Note the two dots: the name must be exactly the one returned by List
WALKING = "Walking.."

# Read the original values first, to restore them afterwards
result = RDK.PluginCommand(ANIMATION_ADDIN, "GetDuration", MODEL + "|" + WALKING)
print("GetDuration:", result)  # "OK: Duration '5000'"
original_duration = get_value(result)
duration = float(original_duration)

result = RDK.PluginCommand(ANIMATION_ADDIN, "GetTicksPerSecond", MODEL + "|" + WALKING)
print("GetTicksPerSecond:", result)  # "OK: Ticks Per Second '2000'"
original_ticks_per_second = get_value(result)
ticks_per_second = float(original_ticks_per_second)

# Number of walking cycles to play at each speed
CYCLES = 2

# First play at normal speed, to compare
result = RDK.PluginCommand(ANIMATION_ADDIN, "Play", MODEL + "|" + WALKING)
print("Play:", result, "at normal speed for %.2f seconds" % (CYCLES * duration / ticks_per_second))
time.sleep(CYCLES * duration / ticks_per_second)
# RDK.PluginCommand(ANIMATION_ADDIN, "Stop", MODEL)

# Then double the ticks per second
# The new value must be a number equal to or greater than 0, otherwise the command returns
# "ERROR: Incorrect ticks per second value" (or "ERROR: Incorrect duration value" for SetDuration)
result = RDK.PluginCommand(ANIMATION_ADDIN, "SetTicksPerSecond", MODEL + "|" + WALKING + "|%g" % (ticks_per_second * 2))
print("SetTicksPerSecond:", result)  # "OK: Ticks Per Second '4000'"

result = RDK.PluginCommand(ANIMATION_ADDIN, "Play", MODEL + "|" + WALKING)
print("Play:", result, "at double speed for %.2f seconds" % (CYCLES * duration / (ticks_per_second * 2)))
time.sleep(CYCLES * duration / (ticks_per_second * 2))  # the same number of cycles at double speed: half the time
RDK.PluginCommand(ANIMATION_ADDIN, "Stop", MODEL)

# Restore the original values, read with GetDuration and GetTicksPerSecond before changing them
# SetDuration changes the length of the animation in ticks in the same way
result = RDK.PluginCommand(ANIMATION_ADDIN, "SetDuration", MODEL + "|" + WALKING + "|" + original_duration)
print("SetDuration:", result)  # "OK: Duration '5000'"
result = RDK.PluginCommand(ANIMATION_ADDIN, "SetTicksPerSecond", MODEL + "|" + WALKING + "|" + original_ticks_per_second)
print("SetTicksPerSecond:", result)  # "OK: Ticks Per Second '2000'"

# Automatic animations: the model chooses its animation by itself, from what it is doing
# The model is a mechanism with 4 joints (X, Y and Z in mm and the rotation around Z in deg): move it like a robot,
# with targets and programs, and the Add-in plays the animation of its motion type:
#   Stand      the model stands still
#   Walk       the model moves
#   Run        the model moves fast (closer to its running speed than to its walking speed), without a load
#   StandLoad  the model stands still with an object attached to one of its tools (Attach instruction)
#   WalkLoad   the model moves with an object attached to one of its tools
# Set the animation of each motion type by name (or by index). The last value is optional: the speed of the model,
# in mm/s, at which the animation plays at its own rate (the speed of the feet while they are on the ground).
# A model that moves slower or faster steps slower or faster, so its feet do not slide
WALKING_SPEED = 1535  # mm/s
MOTIONS = [
    "Stand|Idle",
    "Walk|" + WALKING + "|%g" % WALKING_SPEED,
    "Run|Running|3000",
    "StandLoad|Holding box",
    "WalkLoad|Walking with box|1490",
]
for motion in MOTIONS:
    result = RDK.PluginCommand(ANIMATION_ADDIN, "SetMotion", MODEL + "|" + motion)
    print("SetMotion:", result)  # "OK: Stand 'Idle'", "OK: Walk 'Walking..' at 1535 mm/s", ... or "ERROR: Unknown role"

# Turn the automatic mode on. A new model has it on, and the Play and Stop commands above turned it off
result = RDK.PluginCommand(ANIMATION_ADDIN, "SetMotion", MODEL + "|Auto|On")
print("SetMotion:", result)  # "OK: Auto On"

# Move the model like any other robot: it walks 2 meters forward, turns around and walks back
# Use MoveL to walk in a straight line and MoveJ to turn. The model faces +X when its last joint is 0 deg
human = RDK.Item(MODEL, ITEM_TYPE_ROBOT)
x, y, z, angle = human.Joints().list()
forward_x = x + 2000 * math.cos(math.radians(angle))
forward_y = y + 2000 * math.sin(math.radians(angle))
human.setSpeed(WALKING_SPEED, 240, 2500, 900)  # mm/s, deg/s, mm/s2 and deg/s2

human.MoveL([forward_x, forward_y, z, angle], False)  # do not wait: the next command runs while the model walks
time.sleep(1)

# GetMotion returns "OK: " followed by a JSON object: the animation of each motion type, their speeds,
# and what the model is doing now
result = RDK.PluginCommand(ANIMATION_ADDIN, "GetMotion", MODEL)
state = json.loads(result[len("OK: "):])
print("GetMotion: automatic %s, moving %s, loaded %s, playing '%s'" % (state["Auto"], state["Moving"], state["Loaded"], state["Animation"]))
human.WaitMove()

human.MoveJ([forward_x, forward_y, z, angle + 180])  # turn around
human.MoveL([x, y, z, angle + 180])  # walk back
human.MoveJ([x, y, z, angle])  # turn to the initial orientation: the model stands still and plays 'Idle' again

# Tip: to carry an object, add a tool to the model and use Attach and Detach instructions in its program:
# the model plays its StandLoad and WalkLoad animations while the object is attached

# Restore the simulation speed
RDK.setSimulationSpeed(simulation_speed)

# Save the model as a binary glTF file (.glb), with its meshes, textures, bones and animations
# Use a full path for the file. The extension .glb is added if the file has no extension
# The file holds the model as it was imported: the Model Transformation set in RoboDK is not included
GLB_FILE = os.path.join(tempfile.gettempdir(), "Human.glb")
result = RDK.PluginCommand(ANIMATION_ADDIN, "Save", MODEL + "|" + GLB_FILE)
print("Save:", result)  # "OK: <full path of the file>", or an error such as "ERROR: No such file or directory"

# Load an animated model from a file (GLB, glTF, FBX or Collada, for example), with all its components
# The name of the new item is optional: without it, the model takes the name stored in the file
# The model is added with the size and orientation it has in the file (a glTF file is in meters):
# right click the model and select Model Transformation to change them
if result.startswith("OK"):
    result = RDK.PluginCommand(ANIMATION_ADDIN, "Load", GLB_FILE + "|Human Copy")
    print("Load:", result)  # "OK: Human Copy" (the name of the new item), "ERROR: File not found" or "ERROR: Unable to load the model"

if result.startswith("OK"):
    # The answer holds the name RoboDK gave to the new item: use it like the name of any other model
    copy = result[len("OK: "):]
    result = RDK.PluginCommand(ANIMATION_ADDIN, "List", copy)
    print("List:", result)  # The same animations as the model that was saved

    # Remove the copy from the station
    RDK.Item(copy).Delete()

# Tip: to trigger an animation from a robot program, save a script that only contains the Play command
# and add it to the program with Add Instruction - Program Call Instruction
# This is not needed for standing, walking, running or carrying: the automatic mode plays those animations
