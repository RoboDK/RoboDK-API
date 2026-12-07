"""Benchmark of the RoboDK API round trip, call by call, against a live RoboDK.

Starts its own RoboDK instance (-NEWINSTANCE on a free port, rendering off) and prints the time per call of a set of
representative commands: short and long text replies, item lists, joints and poses, set commands, matrices in both
directions. Each case is the best of 3 runs of N calls.

    python bench_api.py                      # the robodk package of this repository
    python bench_api.py <package dir> label  # another copy, for example a git worktree of another branch
    python bench_api.py --nodelay            # start RoboDK with -API_NODELAY (TCP_NODELAY on both ends)

Run the configurations you want to compare one after the other, never in parallel: they would compete for the CPU.
See docs/socket-buffers.md for the numbers measured when the send and receive buffers were introduced.
"""
import json
import os
import sys
import time

args = [a for a in sys.argv[1:] if not a.startswith('--')]
pkg = args[0] if args else os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
label = args[1] if len(args) > 1 else 'robodk'
nodelay = '--nodelay' in sys.argv
sys.path.insert(0, pkg)
from robodk import robolink, robomath

print("package: " + robolink.__file__)
# ROBODK_BIN: the RoboDK executable to start, if not the installed one (for example a build that is not installed)
RDK = robolink.Robolink(args=['-NEWINSTANCE'] + (['-API_NODELAY'] if nodelay else []), robodk_path=os.environ.get('ROBODK_BIN') or None, close_std_out=True)
if RDK.Connect() != 1:
    sys.exit("RoboDK could not be started")
RDK.Render(False)  # measure the API, not the 3D view
# A station with a 6 axis robot, from this folder: the library of robots is not the same on every platform
RDK.AddFile(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'Robot_2TCP.rdk'))
robot = RDK.Item('', robolink.ITEM_TYPE_ROBOT)
if not robot.Valid():
    RDK.CloseRoboDK()
    sys.exit("no robot in the test station")
for i in range(30):
    RDK.AddFrame("Frame %02d" % i)
RDK.setParam("LONGPARAM", "x" * 2000)
pose = robot.Pose()
obj = RDK.AddPoints([[float(i), float(2 * i), float(3 * i)] for i in range(5000)])
mat = robomath.Mat([[float(i), float(2 * i), 500.0] for i in range(2000)]).tr()
# A flat 4 m square (two triangles) to project the points onto
surface = RDK.AddShape(robomath.Mat([[-2000, -2000, 0], [2000, -2000, 0], [2000, 2000, 0], [-2000, -2000, 0], [2000, 2000, 0], [-2000, 2000, 0]]).tr())

cases = [
    ("Version()          text 12 B", 2000, lambda: RDK.Version()),
    ("robot.Name()       text", 2000, lambda: robot.Name()),
    ("getParam 2000 B    text", 2000, lambda: RDK.getParam("LONGPARAM")),
    ("ItemList()         ~35 items", 2000, lambda: RDK.ItemList()),
    ("robot.Joints()     6 doubles", 2000, lambda: robot.Joints()),
    ("robot.Pose()       128 B", 2000, lambda: robot.Pose()),
    ("robot.setJoints    send 6", 2000, lambda: robot.setJoints([0, 0, 0, 0, 0, 0])),
    ("robot.setPose      send 128 B", 2000, lambda: robot.setPose(pose)),
    ("SolveIK_All        matrix", 2000, lambda: robot.SolveIK_All(pose)),
    ("GetPoints 5000     120 KB in", 300, lambda: obj.GetPoints(robolink.FEATURE_POINT)),
    ("ProjectPoints 2000 48 KB out, 96 KB in", 300, lambda: RDK.ProjectPoints(mat, surface, robolink.PROJECTION_CLOSEST)),
]

results = {}
for name, reps, fn in cases:
    fn()
    fn()
    best = None
    for _ in range(3):
        t0 = time.perf_counter()
        for _ in range(reps):
            fn()
        dt = (time.perf_counter() - t0) / reps * 1e6
        best = dt if best is None else min(best, dt)
    results[name] = best
    print("%-32s %9.1f us/call" % (name, best), flush=True)

RDK.CloseRoboDK()
if RDK.NEW_INSTANCE is not None:
    RDK.NEW_INSTANCE.wait(15)
out = "bench_%s%s.json" % (label, "_nodelay" if nodelay else "")
with open(out, "w") as f:
    json.dump(results, f, indent=1)
print("saved " + out)
