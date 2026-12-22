# RoboDK API speed, measured

How fast each kind of API call is, measured against a live RoboDK, across the three combinations that
matter: the client library before and after the send and receive buffers, and RoboDK before and after
the matching server-side changes.

| Column | Client library | RoboDK |
|---|---|---|
| **no buffer, <= 6.2.4** | before the buffers (robodk 6.1.0) | before the server-side changes (6.2.3.27063) |
| **buffer, <= 6.2.4** | with the buffers (robodk 6.1.1) | before the server-side changes (6.2.3.27063) |
| **buffer, > 6.2.4** | with the buffers (robodk 6.1.1) | with the server-side changes (6.2.4.27092) |

Read column 1 against column 2 for what the client gained, and column 2 against column 3 for what
RoboDK gained. See [socket-buffers.md](socket-buffers.md) for what the client change actually was.

## How to reproduce

```bash
cd Python/tests

# the library in this repository, against the RoboDK that is installed
python bench_api.py --label after

# another copy of the library, for example a git worktree of an older commit
python bench_api.py --label before --package /path/to/older/Python

# another RoboDK build. A deploy folder usually ships only the example stations,
# so point --library at an installed RoboDK to load the identical robot
python bench_api.py --label v625 --robodk "C:/path/to/bin/RoboDK.exe" --library "C:/RoboDK/Library"

python bench_compare.py bench_before.json bench_after.json
```

`bench_api.py` starts its own RoboDK with `-NEWINSTANCE` on a free port and calls `RDK.Render(False)`
straight after connecting, so what is timed is the API and the socket rather than the 3D view. It
builds the same station every time: an ABB IRB 120, thirty frames, a 5000 point cloud, a flat surface
to project onto and a 6000 triangle mesh. Each case is the best of three runs of N calls.

Three rules for numbers that mean anything. **Never run two configurations at the same time**, because
they compete for the processor. **Alternate the order** across passes and keep the best time of each
case, which is what the table below did: two passes over all three configurations, forwards then
backwards. And **do not compare across sessions**: a call that takes 45 µs on a quiet machine can read
110 µs on a busy one, so only numbers measured back to back are comparable.

## Results

Windows 11, Python 3.12, loopback connection, rendering off. Microseconds per call, lower is better.

| Call | no buffer, <= 6.2.4 | buffer, <= 6.2.4 | buffer, > 6.2.4 |
|---|---:|---:|---:|
| **Text replies, RoboDK to client** | | | |
| `Version()` 12 B | 93.7 | 45.0 | 46.3 |
| `robot.Name()` short | 65.2 | 42.1 | 44.8 |
| `getParam()` 200 B | 299.8 | 42.9 | 46.0 |
| `getParam()` 2 KB | 2549.6 | 49.1 | 48.1 |
| `getParam()` 20 KB | 24984 | 67.3 | 67.6 |
| `ItemList(list_names=True)` ~35 names | 506.1 | 58.7 | 62.0 |
| **Long strings, client to RoboDK** | | | |
| `setParam()` 2 KB | 128.0 | 139.3 | 54.2 |
| `setParam()` 20 KB | 957.2 | 956.8 | 131.4 |
| `setParam()` 200 KB | 8487.1 | 8710.7 | 1049.8 |
| **Item lists** | | | |
| `ItemList()` ~35 items | 163.9 | 68.0 | 69.0 |
| `getOpenStations()` | 45.4 | 43.0 | 42.3 |
| `Item(name)` lookup | 45.5 | 45.3 | 46.4 |
| **Small values in** | | | |
| `robot.Joints()` 6 doubles | 45.5 | 47.2 | 47.7 |
| `robot.Pose()` 128 B | 44.3 | 46.7 | 47.4 |
| `robot.JointsConfig()` | 53.2 | 55.7 | 54.7 |
| `robot.Visible()` 1 int | 40.2 | 41.6 | 42.9 |
| **Small values out** | | | |
| `robot.setJoints()` | 50.2 | 46.8 | 46.5 |
| `robot.setPose()` 128 B | 109.6 | 118.4 | 119.4 |
| `setParam()` 200 B | 51.5 | 52.4 | 46.4 |
| **Kinematics** | | | |
| `robot.SolveFK()` | 49.6 | 50.8 | 48.8 |
| `robot.SolveIK()` | 47.7 | 49.5 | 49.5 |
| `robot.SolveIK_All()` | 49.5 | 50.4 | 50.5 |
| **Matrices** | | | |
| `GetPoints()` 5000 points, 120 KB in | 2844.7 | 1995.0 | 2028.5 |
| `ProjectPoints()` 2000 points, 48 KB out | 1680.0 | 1335.7 | 1319.8 |
| `AddPoints()` 5000 points, 120 KB out | 3467.2 | 3382.6 | 3703.8 |
| `AddShape()` 216 KB out | 6247.2 | 3032.6 | 2999.7 |
| **Station tree** | | | |
| `AddFrame()` + `Delete()` | 1236.6 | 1232.0 | 1258.7 |
| `AddTarget()` + `Delete()` | 1384.3 | 1388.1 | 1412.2 |
| `setName()` | 44.2 | 45.2 | 40.2 |
| **File transfer** | | | |
| `FileGet()` 0.4 MB station | not available | 51635 | 50973 |
| `FileSet()` 0.4 MB station | not available | 9492 | 9035 |

`FileSet` and `FileGet` were added to `Robolink` in robodk 6.1.1, so the first column has nothing to
show. Both are noisy, because `FileSet` closes and reopens the connection on the desktop path; treat
them as an order of magnitude rather than a precise figure.

## What the numbers say

**The two changes fixed the same bug in opposite directions, and neither touched the other's rows.**
Reading a line used to cost one system call or one virtual call per character, on the client for
replies and in RoboDK for strings arriving. Column 1 to 2 fixes the replies: a 20 KB parameter falls
from 25 ms to 67 µs. Column 2 to 3 fixes the other direction: a 200 KB `setParam` falls from 8.7 ms
to 1.0 ms. Each is flat in the other's rows, which is what you want to see, because it means both
diagnoses were right.

**Reading no longer costs more for being longer.** A 20 KB reply and a 200 byte reply now take
essentially the same time, 67 µs against 46 µs, where they used to differ by a factor of eighty.

**A round trip costs about 45 µs and the client is a small part of it.** Instrumenting the socket
shows roughly 32 µs waiting for RoboDK, about 10 µs in the send system call, and 2 to 5 µs of Python.
Every row in "small values" and "kinematics" is that floor, which is why none of them moved in either
direction. Making `Joints()` or `Pose()` faster is no longer a client problem, and it was not a line
reading problem either.

**Several commands in one call still cost several round trips.** `AddFrame()` plus `Delete()` is two
commands, `AddTarget()` is four, and they sit near 1.3 ms in all three columns. The way to improve
those is fewer round trips, not faster ones.

**Large geometry is RoboDK building it.** `AddPoints` and the station tree rows are flat throughout.
`AddShape` halved between columns 1 and 2, which is the client no longer chunking a 216 KB mesh
through its own send loop, and `GetPoints` improved for the same reason on the receiving side.

## Custom communication objects are different

Only a real socket is read ahead. A custom `com_object`, such as the WebSocket wrapper used with
RoboDK for Web, is asked for exactly the bytes needed, which is the contract those wrappers were
written for. Text replies on that path are still read one byte at a time, and the buffers made them
slower. Measured with an instant in-memory transport and no network at all, which is why the third
column cannot differ: RoboDK is not involved in this measurement.

| Reply | no buffer, <= 6.2.4 | buffer, <= 6.2.4 | buffer, > 6.2.4 |
|---|---:|---:|---:|
| `Name()` 11 B | 2.3 | 5.1 | 5.1, RoboDK not involved |
| `Name()` 2 KB | 216 | 868 | 868, RoboDK not involved |
| `Name()` 20 KB | 4893 | 14382 | 14382, RoboDK not involved |

This is pure client time, and over a WebSocket the round trip usually dominates. It is worth fixing by
accumulating into a `bytearray` on that path rather than a list of one-byte pieces, which would
restore parity without changing the contract.

## Measuring a future RoboDK build

Keep the library fixed and vary RoboDK, with `--library` pointing at an installed copy so both builds
load the identical robot:

```bash
cd Python/tests
python bench_api.py --label v624 --robodk "C:/RoboDK/bin/RoboDK.exe" --library "C:/RoboDK/Library"
python bench_api.py --label v625 --robodk "C:/path/to/new/bin/RoboDK.exe" --library "C:/RoboDK/Library"
python bench_compare.py bench_v624.json bench_v625.json --names 6.2.4 6.2.5
```

A warning drawn from doing this once. Before the 6.2.4 run, this section predicted movement in the
per-round-trip floor, in the station tree operations and in large geometry. All three were flat, and
the real gain was somewhere the benchmark could not see at all, because every text case sent a short
command and read a long reply, which exercises RoboDK writing rather than reading. The `setParam`
cases were added for that run and are where the whole improvement appeared.

So when a build changes something on the server, check first that a case exists which travels in the
right direction. A table full of "same" more often means the benchmark is pointed the wrong way than
that nothing changed.
