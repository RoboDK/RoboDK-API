"""Speed benchmark of the RoboDK API: one line per kind of call, timed against a live RoboDK.

It starts its own RoboDK (-NEWINSTANCE, on a free port) with rendering off, so what is measured is the
API and the socket rather than the 3D view. Every case is the best of 3 runs of N calls, and the best
of several runs is used because the minimum is the measurement least disturbed by other load.

    python bench_api.py                                   # the robodk package of this repository
    python bench_api.py --label before --package <dir>    # another copy, e.g. a git worktree
    python bench_api.py --label v624 --robodk <exe>       # another RoboDK build
    python bench_api.py --nodelay                         # start RoboDK with -API_NODELAY
    python bench_api.py --quick                           # fewer repetitions, for a smoke test

Results are written to bench_<label>.json. Compare two of them with bench_compare.py.
Never run two configurations at the same time: they compete for the processor and the numbers lie.

See docs/api-benchmarks.md for measured results and what they mean.
"""
import argparse
import json
import os
import sys
import time

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument('--package', default=None, help='folder that holds the robodk package to measure')
parser.add_argument('--label', default='robodk', help='name for the result file')
parser.add_argument('--robodk', default=None, help='RoboDK executable to start')
parser.add_argument('--library', default=None, help='folder with the robot files (default: the Library of the RoboDK being measured, then the installed one)')
parser.add_argument('--nodelay', action='store_true', help='start RoboDK with -API_NODELAY')
parser.add_argument('--quick', action='store_true', help='fewer repetitions')
parser.add_argument('--out', default=None, help='result file (default bench_<label>.json)')
args = parser.parse_args()

sys.path.insert(0, args.package or os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from robodk import robolink, robomath

ROBOT = 'ABB-IRB-120-3-0-6.robot'
SCALE = 0.1 if args.quick else 1.0


def library_file(name):
    """The robot file the station is built from.

    Every configuration that is going to be compared has to load the same file, so a build whose own
    Library folder does not carry it (a deploy folder usually ships only the example stations) falls
    back to the Library of the installed RoboDK."""
    tried = []
    for folder in (args.library,
                   os.path.join(os.path.dirname(os.path.dirname(args.robodk or '')), 'Library') if args.robodk else None,
                   os.path.join(os.path.dirname(os.path.dirname(robolink.getPathRoboDK() or '')), 'Library')):
        if not folder:
            continue
        path = os.path.join(folder, name)
        tried.append(path)
        if os.path.isfile(path):
            return path
    sys.exit('robot file not found: %s\nlooked in:\n  %s' % (name, '\n  '.join(tried)))


print('package: ' + robolink.__file__)
start_args = ['-NEWINSTANCE'] + (['-API_NODELAY'] if args.nodelay else [])
RDK = robolink.Robolink(args=start_args, robodk_path=args.robodk, close_std_out=True)
if RDK.Connect() != 1:
    sys.exit('RoboDK could not be started')

RDK.Render(False)  # measure the API, not the 3D view
print('RoboDK:  ' + RDK.Version())

# ---------------------------------------------------------------------------------------------------
# The station: a robot, enough frames for the item list to be worth something, a point cloud and a
# surface to project onto
# ---------------------------------------------------------------------------------------------------
robot = RDK.AddFile(library_file(ROBOT))
if not robot.Valid():
    sys.exit('robot not found: ' + library_file(ROBOT))

frames = [RDK.AddFrame('Frame %02d' % i) for i in range(30)]
pose = robot.Pose()
joints = robot.Joints().list()
RDK.setParam('PARAM200', 'x' * 200)
RDK.setParam('PARAM2000', 'x' * 2000)
RDK.setParam('PARAM20000', 'x' * 20000)

points = [[float(i), float(2 * i), 500.0] for i in range(5000)]
cloud = RDK.AddPoints(points)
project_in = robomath.Mat([[float(i), float(2 * i), 500.0] for i in range(2000)]).tr()
surface = RDK.AddShape(robomath.Mat([[-2000, -2000, 0], [2000, -2000, 0], [2000, 2000, 0],
                                     [-2000, -2000, 0], [2000, 2000, 0], [-2000, 2000, 0]]).tr())
mesh = robomath.Mat([[float(i % 97) * 10, float(i // 97) * 10, 0.0] for i in range(6000)]).tr()
bigname = robot.Name()


def add_and_delete():
    item = RDK.AddFrame('Temp frame')
    item.Delete()


def new_target_move():
    target = RDK.AddTarget('Temp target', None, robot)
    target.setAsJointTarget()
    target.setJoints(joints)
    target.Delete()


# (group, name, repetitions, callable). Heavy cases get fewer repetitions.
CASES = [
    ('Text replies', 'Version()                 12 B', 2000, lambda: RDK.Version()),
    ('Text replies', 'robot.Name()              short', 2000, lambda: robot.Name()),
    ('Text replies', 'getParam()                200 B', 2000, lambda: RDK.getParam('PARAM200')),
    ('Text replies', 'getParam()                2 KB', 2000, lambda: RDK.getParam('PARAM2000')),
    ('Text replies', 'getParam()                20 KB', 1000, lambda: RDK.getParam('PARAM20000')),
    ('Text replies', 'ItemList(list_names=True) ~35 names', 1000, lambda: RDK.ItemList(list_names=True)),

    ('Item lists', 'ItemList()                ~35 items', 1000, lambda: RDK.ItemList()),
    ('Item lists', 'getOpenStations()         1 station', 2000, lambda: RDK.getOpenStations()),
    ('Item lists', 'Item(name)                lookup', 2000, lambda: RDK.Item(bigname)),

    ('Small values in', 'robot.Joints()            6 doubles', 2000, lambda: robot.Joints()),
    ('Small values in', 'robot.Pose()              128 B', 2000, lambda: robot.Pose()),
    ('Small values in', 'robot.JointsConfig()      3 doubles', 2000, lambda: robot.JointsConfig(joints)),
    ('Small values in', 'robot.Visible()           1 int', 2000, lambda: robot.Visible()),

    ('Small values out', 'robot.setJoints()         6 doubles', 2000, lambda: robot.setJoints(joints)),
    ('Small values out', 'robot.setPose()           128 B', 2000, lambda: robot.setPose(pose)),
    ('Small values out', 'setParam()                200 B', 2000, lambda: RDK.setParam('PARAM200', 'y' * 200)),

    # Long strings travelling towards RoboDK. These are what RoboDK's own line reader costs, as opposed
    # to the getParam cases above, which measure the reply coming back.
    ('Text out', 'setParam()                2 KB', 2000, lambda: RDK.setParam('PARAM2000', 'y' * 2000)),
    ('Text out', 'setParam()                20 KB', 1000, lambda: RDK.setParam('PARAM20000', 'y' * 20000)),
    ('Text out', 'setParam()                200 KB', 300, lambda: RDK.setParam('PARAMBIG', 'y' * 200000)),

    ('Kinematics', 'robot.SolveFK()           128 B in', 2000, lambda: robot.SolveFK(joints)),
    ('Kinematics', 'robot.SolveIK()           6 doubles', 2000, lambda: robot.SolveIK(pose)),
    ('Kinematics', 'robot.SolveIK_All()       matrix', 2000, lambda: robot.SolveIK_All(pose)),

    ('Matrices', 'GetPoints() 5000          120 KB in', 300, lambda: cloud.GetPoints(robolink.FEATURE_POINT)),
    ('Matrices', 'ProjectPoints() 2000      48 KB out', 300,
     lambda: RDK.ProjectPoints(project_in, surface, robolink.PROJECTION_CLOSEST)),
    ('Matrices', 'AddPoints() 5000          120 KB out', 100, lambda: RDK.AddPoints(points).Delete()),
    ('Matrices', 'AddShape() 2000 triangles 216 KB out', 100, lambda: RDK.AddShape(mesh).Delete()),

    ('Station tree', 'AddFrame() + Delete()     2 commands', 1000, add_and_delete),
    ('Station tree', 'AddTarget() + Delete()    4 commands', 300, new_target_move),
    ('Station tree', 'setName()                 text out', 1000, lambda: frames[0].setName('Frame 00')),
]

# FileSet and FileGet only exist since robodk 6.1.1; skip them on an older package
station_file = None
if hasattr(RDK, 'FileGet') and hasattr(RDK, 'FileSet'):
    import tempfile
    station_file = os.path.join(tempfile.mkdtemp(prefix='bench_rdk_'), 'Station.rdk')
    RDK.FileGet(station_file)
    size_mb = os.path.getsize(station_file) / (1024.0 * 1024.0)
    CASES += [
        ('File transfer', 'FileGet() station         %.1f MB in' % size_mb, 20,
         lambda: RDK.FileGet(station_file)),
        ('File transfer', 'FileSet() station         %.1f MB out' % size_mb, 20,
         lambda: RDK.FileSet(station_file, os.path.join(os.path.dirname(station_file), 'copy.rdk'),
                             load_file=False, close_stations=False)),
    ]

# ---------------------------------------------------------------------------------------------------
results = {}
groups = {}
for group, name, reps, fn in CASES:
    reps = max(3, int(reps * SCALE))
    fn()
    fn()  # warm up
    best = None
    for _ in range(3):
        t0 = time.perf_counter()
        for _ in range(reps):
            fn()
        dt = (time.perf_counter() - t0) / reps * 1e6
        best = dt if best is None else min(best, dt)
    results[name] = best
    groups[name] = group
    print('%-14s %-38s %9.1f us/call' % (group, name, best), flush=True)

RDK.CloseRoboDK()
if RDK.NEW_INSTANCE is not None:
    RDK.NEW_INSTANCE.wait(20)

out = args.out or ('bench_%s%s.json' % (args.label, '_nodelay' if args.nodelay else ''))
with open(out, 'w') as f:
    json.dump({'label': args.label, 'package': robolink.__file__, 'groups': groups,
               'results': results, 'quick': args.quick, 'nodelay': args.nodelay}, f, indent=1)
print('saved ' + out)
