# RoboDK API speed, measured

How fast each kind of API call is, measured against a live RoboDK, and what changed when the send and
receive buffers were added in robodk 6.1.1 (see [socket-buffers.md](socket-buffers.md)).

This is also meant as a **baseline to measure RoboDK itself against**. The client is now a small part
of most calls, so the next improvements have to come from the RoboDK side. Re-running the same
benchmark against a newer RoboDK build and comparing the two result files shows what that side gained.

The numbers below were taken against **RoboDK 6.2.3.27063**. The server-side changes to the API are
expected in the **next build, probably 6.2.4**, which is what this baseline exists to be compared
against. Keep the result file of a run so there is something to compare with.

## How to reproduce

```bash
cd Python/tests

# the library in this repository, against the RoboDK that is installed
python bench_api.py --label after

# another copy of the library, for example a git worktree of an older commit
python bench_api.py --label before --package /path/to/older/Python

# the same library against another RoboDK build
python bench_api.py --label v624 --robodk "C:/RoboDK-6.2.4/bin/RoboDK.exe"

python bench_compare.py bench_before.json bench_after.json
```

`bench_api.py` starts its own RoboDK with `-NEWINSTANCE` on a free port and calls `RDK.Render(False)`
straight after connecting, so what is timed is the API and the socket rather than the 3D view. It
builds the same station every time: an ABB IRB 120, thirty frames, a 5000 point cloud, a flat surface
to project onto and a 6000 triangle mesh. Each case is the best of three runs of N calls.

Two rules for trustworthy numbers. **Never run two configurations at the same time**, because they
compete for the processor. And **alternate the order** across rounds, which is what the numbers below
did: four full passes, `after, before, before, after`, keeping the best time of each case.

## Results

Windows 11, Python 3.12, RoboDK 6.2.3.27063, loopback connection, rendering off. Microseconds per
call, lower is better. "before" is the library without the buffers, "after" is robodk 6.1.1.

| Call | before (µs) | after (µs) | Change |
|---|---:|---:|---|
| **Text replies** | | | |
| `Version()` 12 B | 103.1 | 49.4 | 2.1x faster |
| `robot.Name()` short | 67.8 | 45.7 | 1.5x faster |
| `getParam()` 200 B | 305.3 | 47.7 | 6.4x faster |
| `getParam()` 2 KB | 3991.0 | 52.7 | 76x faster |
| `getParam()` 20 KB | 58490.7 | 103.2 | 567x faster |
| `ItemList(list_names=True)` ~35 names | 518.7 | 86.8 | 6.0x faster |
| **Item lists** | | | |
| `ItemList()` ~35 items | 172.1 | 93.7 | 1.8x faster |
| `getOpenStations()` | 73.6 | 65.3 | 1.1x faster |
| `Item(name)` lookup | 69.2 | 66.4 | same |
| **Small values in** | | | |
| `robot.Joints()` 6 doubles | 66.5 | 66.1 | same |
| `robot.Pose()` 128 B | 57.3 | 65.8 | same, see below |
| `robot.JointsConfig()` | 71.0 | 74.3 | same |
| `robot.Visible()` 1 int | 45.0 | 63.7 | same, see below |
| **Small values out** | | | |
| `robot.setJoints()` | 52.4 | 70.1 | same, see below |
| `robot.setPose()` 128 B | 117.0 | 115.5 | same |
| `setParam()` 200 B | 54.8 | 72.6 | same, see below |
| **Kinematics** | | | |
| `robot.SolveFK()` | 112.2 | 69.6 | 1.6x faster |
| `robot.SolveIK()` | 105.9 | 70.3 | 1.5x faster |
| `robot.SolveIK_All()` | 90.1 | 73.7 | 1.2x faster |
| **Matrices** | | | |
| `GetPoints()` 5000 points, 120 KB in | 5693.2 | 3469.8 | 1.6x faster |
| `ProjectPoints()` 2000 points, 48 KB out | 3260.3 | 2281.1 | 1.4x faster |
| `AddPoints()` 5000 points, 120 KB out | 5878.2 | 6321.8 | same |
| `AddShape()` 216 KB out | 5276.0 | 5146.5 | same |
| **Station tree** | | | |
| `AddFrame()` + `Delete()` | 1252.8 | 1253.9 | same |
| `AddTarget()` + `Delete()` | 1421.7 | 1399.0 | same |
| `setName()` | 48.1 | 62.1 | same, see below |

New in 6.1.1, so there is nothing to compare against: `FileGet()` of a 0.4 MB station, 55.4 ms, and
`FileSet()` of the same station, 4.2 ms. `FileGet` is dominated by RoboDK serialising the station, not
by the transfer.

### The rows marked "see below"

Five of the smallest calls first came out 15 to 20 µs slower, which would have been a real concern
since they are the most common calls in a script. They are not. Re-measured on their own with 4000
calls per run and three alternating rounds, they are the same or faster:

| Call | before (µs) | after (µs) | Change |
|---|---:|---:|---|
| `Version()` | 111.8 | 90.8 | 1.23x faster |
| `robot.Joints()` | 88.3 | 87.9 | same |
| `robot.Pose()` | 108.0 | 108.5 | same |
| `robot.Visible()` | 94.8 | 82.1 | 1.15x faster |
| `robot.setJoints()` | 112.2 | 87.9 | 1.28x faster |
| `robot.setPose()` | 136.4 | 139.1 | same |
| `setParam()` 200 B | 109.5 | 97.9 | 1.12x faster |
| `robot.Name()` | 113.1 | 98.7 | 1.15x faster |

The absolute numbers in this second table are higher than in the first because the machine was busier;
only the comparison within a run means anything. The lesson for anyone re-running this: a single pass
is not enough for a call that takes under about 100 µs.

## What the numbers say

**Text replies no longer depend on their length.** Reading a reply used to cost one system call per
character, so a 20 KB parameter took 58 ms. It now costs one system call whatever the size. This is
the single largest change, and it is why anything that returns names or lists got faster.

**A round trip costs about 50 to 70 µs and the client is a small part of it.** Instrumenting the
socket shows roughly 32 µs waiting for RoboDK, about 10 µs in the send system call, and 2 to 5 µs of
Python. Making `Joints()` or `Pose()` meaningfully faster is no longer a client problem.

**Several commands in one call still cost several round trips.** `AddFrame()` plus `Delete()` is two
commands, `AddTarget()` is four, and they land near 1.3 ms because each waits for RoboDK. The way to
improve those is fewer round trips, not faster ones.

**Large payloads are limited by RoboDK, not by the socket.** Sending a 216 KB mesh or 120 KB of points
is unchanged, because the time goes into RoboDK building the geometry. Receiving large matrices did
improve, since that is the client decoding them.

## Custom communication objects are different

Only a real socket is read ahead. A custom `com_object`, such as the WebSocket wrapper used with
RoboDK for Web, is asked for exactly the bytes needed, which is the contract those wrappers were
written for. Text replies on that path are therefore still read one byte at a time, and they are now
slower than before the buffers, measured with an instant in-memory transport and no network:

| Reply | before (µs) | after (µs) |
|---|---:|---:|
| `Name()` 11 B | 2.3 | 5.1 |
| `Name()` 2 KB | 216 | 868 |
| `Name()` 20 KB | 4893 | 14382 |

This is pure client time; over a WebSocket the round trip usually dominates. It is worth fixing by
accumulating into a `bytearray` on that path rather than a list of one-byte pieces, which would
restore parity without changing the contract.

## Measuring a new RoboDK build

This is the intended use from here on, and the reason the table above exists. Keep the library fixed
and vary RoboDK. Replace the second path with whichever build carries the server-side changes; it is
expected to be 6.2.4:

```bash
cd Python/tests
python bench_api.py --label v623 --robodk "C:/RoboDK/bin/RoboDK.exe"
python bench_api.py --label v624 --robodk "C:/RoboDK-6.2.4/bin/RoboDK.exe"
python bench_compare.py bench_v623.json bench_v624.json --names 6.2.3 6.2.4
```

Where to expect movement, given that the client is no longer the bottleneck: the per-round-trip floor,
which is RoboDK parsing a command and replying; the station tree operations, which are several round
trips each; and large geometry, which is RoboDK building it. The text reply rows should stay flat,
because they are already down to one system call.
