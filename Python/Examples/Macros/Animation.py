# This example shows how to use the Animation Add-in's API commands to control the animations of a model
# General format of the Animation Add-in's commands: RDK.PluginCommand("Animation Plugin", "CommandName", "Model|Animation|Value")
#
# Model is the name of the animated model in the station tree.
# Animation is the name of an animation (as returned by the List command) or its index in that list, starting at 0.
# Model names, animation names and command names are case-insensitive.
#
# Every command returns a string: "OK..." or "LIST: ..." on success, and "ERROR: ..." when the command failed
# (for example "ERROR: Model not found" or "ERROR: Animation index/name not found").
#
# This example uses the human model provided with the Add-in: select Utilities - Add Human Model before running it.
# Animation Add-in Documentation: https://robodk.com/doc/en/Addin-Animation.html

from robodk.robolink import *  # API to communicate with RoboDK for simulation and offline/online programming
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

# Tip: to trigger an animation from a robot program, save a script that only contains the Play command
# and add it to the program with Add Instruction - Program Call Instruction
