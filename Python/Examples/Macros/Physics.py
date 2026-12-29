# This example shows how to use the Physics Add-in's API commands to simulate objects that fall, collide and rest on each other.
# General format of the Physics Add-in's commands: RDK.PluginCommand("Physics Plugin", "CommandName", "Value")
#
# Command names are case-insensitive. Every command returns a string:
# "OK" or the requested value on success, and "ERROR: ..." otherwise, so always check the result.
# The settings (gravity, ground, groundVisible, groundPosition, groundDirection, groundSize, maxHulls, resolution)
# return the current value, and set it first when a value is given.
#
# An object takes part in the simulation as one of three kinds of body:
#   makeDynamic     Free Object: the physics simulation moves it (it falls, rolls and gets pushed)
#   makeStatic      Fixed Obstacle: it stays where RoboDK puts it, and other objects rest on it
#   makeKinematic   Moving Obstacle: RoboDK moves it (a robot, a tool, a program) and it pushes other objects
# The value of these commands is a regular expression matched against the object names.
#
# This example builds its own station: a table and a few boxes above it. No other file is required.
# The Physics Add-in must be enabled in RoboDK (Tools - Add-ins).

from robodk.robolink import *  # API to communicate with RoboDK for simulation and offline/online programming
from robodk.robomath import *  # Robot toolbox (poses and math)
import json
import time

# Any interaction with RoboDK must be done through RDK:
RDK = Robolink()

PHYSICS = "Physics Plugin"


def physics(command, value=""):
    """Sends a command to the Physics Add-in and stops the script if the command fails."""
    result = RDK.PluginCommand(PHYSICS, command, value)
    if result.startswith("ERROR"):
        raise Exception("Physics command %s failed: %s" % (command, result))

    return result


def box_triangles(size_x, size_y, size_z):
    """Returns the triangles of a closed box, as a list of vertices grouped by 3.
    The box is centered on X and Y and stands on Z=0. Sizes are in mm."""
    x = size_x / 2.0
    y = size_y / 2.0
    z = size_z
    corners = [[-x, -y, 0], [x, -y, 0], [x, y, 0], [-x, y, 0], [-x, -y, z], [x, -y, z], [x, y, z], [-x, y, z]]
    faces = [
        [0, 2, 1], [0, 3, 2],  # bottom
        [4, 5, 6], [4, 6, 7],  # top
        [0, 1, 5], [0, 5, 4],  # front
        [1, 2, 6], [1, 6, 5],  # right
        [2, 3, 7], [2, 7, 6],  # back
        [3, 0, 4], [3, 4, 7],  # left
    ]
    return [corners[index] for face in faces for index in face]


def physics_status():
    """Returns the status of the Add-in as a dictionary, for example:
    {'enabled': 1, 'bodies': 6, 'pending': 0, 'conveyors': 0}"""
    fields = physics("status").split(";")
    return dict((name, int(value)) for name, value in (field.split("=") for field in fields))


# Create a table: a flat box, 600 mm above the floor
table = RDK.AddShape(box_triangles(1000, 800, 40))
table.setName("Physics Table")
table.setPose(transl(0, 0, 600))
table.setColor([0.5, 0.5, 0.5, 1])

# Create a few boxes above the table, slightly turned so they tumble when they land
boxes = []
for i in range(5):
    box = RDK.AddShape(box_triangles(150, 100, 80))
    box.setName("Physics Box %i" % (i + 1))
    box.setPose(transl(-200 + 100 * i, 30 * i - 60, 900 + 150 * i) * rotx(0.2 * i) * roty(0.1 * i))
    box.setColor([0.9, 0.6, 0.2, 1])
    boxes.append(box)

# Physics follows the RoboDK simulation time: it runs at the simulation speed and stops when the simulation is paused.
# RoboDK simulates 5 times faster than real time by default, so set the speed to 1 to see the objects fall in real time
RDK.setSimulationSpeed(1)

# Gravity vector, in m/s2, in station coordinates. Without a value the command returns the current vector
print("Gravity:", physics("gravity"))
physics("gravity", "0,0,-9.81")

# The ground is a plane the objects cannot fall through. Position in mm, direction as a vector (it is normalized),
# size in mm (the size is only what is drawn: the plane has no edges)
physics("ground", "1")
physics("groundPosition", "0,0,0")
physics("groundDirection", "0,0,1")
physics("groundSize", "4000")

# groundVisible only changes what is drawn: a hidden ground still holds the objects, and "ground" is what takes it
# out of the simulation. Use 0 in a station that has a floor of its own at the same height
physics("groundVisible", "1")

# Optional: choose the collision shape of a Free Object before it is added to the simulation.
# It is stored in the object: decomposition (several convex parts, the default), convexhull, box, cylinder or sphere.
# A box is the fastest shape and the most stable one to stack
for box in boxes:
    box.setParam("Physics/Shape", b"box")

# Add the objects to the simulation. The value is a regular expression matched against the object names
physics("makeStatic", "^Physics Table$")
physics("makeDynamic", "^Physics Box \\d+$")

# Objects are converted in the background. Wait until no conversion is pending before relying on the simulation
while physics_status()["pending"] > 0:
    time.sleep(0.1)

print("Status:", physics("status"))

# The first time an object is added to the simulation, the Add-in chooses its material: from a word in its name
# ("Physics Box 1" is a box, so it is Cardboard) or, when the name says nothing, from its colour (the grey table is
# Metal). The material is saved with the object. materialDetect looks again, in place of the material the objects
# have: use it after you rename or recolour them. The value is a regular expression matched against the object names.
# It returns the number of objects a material was found for; the others use the default material
count = physics("materialDetect", "^Physics Box \\d+$")
print("Boxes with a material found from their name or colour:", count)

# The station has a library of materials: list them and read the properties of one, as a JSON object
print("Materials:", physics("materials").split("|"))
print("Wood:", json.loads(physics("materialGet", "Wood")))

# Make a new material, or change one that exists: give its name and the properties to set.
# Density in kg/m3, friction from 0 to 2, restitution (bounciness) from 0 to 1.
# The properties that are not given keep their value, or take the default value for a new material
rubber = {"name": "Physics Rubber", "density": 1100, "staticFriction": 1.1, "dynamicFriction": 0.9, "restitution": 0.7, "color": "#303030"}
physics("materialSet", json.dumps(rubber))

# Assign a material to the boxes: it sets their mass (from the density), friction and restitution.
# The value is "pattern=Material". The material must exist in the material library of the station.
# It returns the number of objects that matched
count = physics("material", "^Physics Box \\d+$=Physics Rubber")
print("Boxes made of rubber:", count)

# The ground has a material of its own, and so have the objects, the robots and the tools with no material assigned
print("Ground material:", physics("materialGround"))
print("Default material of objects:", physics("materialDefault"))
print("Default material of robots and mechanisms:", physics("materialRobot"))
print("Default material of tools:", physics("materialTool"))

# Enable physics (it is enabled by default when the Add-in loads) and let the boxes fall on the table
physics("enable")
time.sleep(5)

# Move the table: a Fixed Obstacle follows its object in RoboDK, and the boxes on it react
table.setPose(transl(0, 0, 600) * rotx(15 * pi / 180))
time.sleep(5)

# Put every object back where it was when it was added to the simulation.
# The table is put where it is now in RoboDK, so set it flat again first
table.setPose(transl(0, 0, 600))
physics("reset")
time.sleep(5)

# Remove the boxes from the simulation: they stay where they are and no longer collide
physics("releaseItems", "^Physics Box \\d+$")

# Remove everything else from the simulation and disable physics
physics("clear")

# Remove the material made by this example: the boxes go back to the default material
physics("materialRemove", "Physics Rubber")
physics("disable")
