# Socket buffers in the Python API

The Python API talks to RoboDK over one TCP connection with a simple request and reply protocol: the client sends a
command name followed by its parameters, then reads the reply followed by a status code. Since robodk 6.1.1 every byte
of that traffic goes through two small buffers owned by the `Robolink` object: one for sending and one for receiving.
The wire protocol is unchanged. RoboDK does not know the difference, and every other language binding keeps working.

This document explains what changed, what it gained, how it was verified and what could still be done.

## Why

Before the change, `_rec_line` read a text reply with one `recv(1)` system call per character. A 2000 character reply
such as a long station parameter cost 2000 system calls, about 1.3 µs each on Windows, so 2.9 ms for a call whose
round trip to RoboDK takes 50 µs. On the sending side each field of a command (`_send_line`, `_send_item`, `_send_int`
and so on) was its own `send` call, so a command such as `setJoints` left as three TCP segments. With Nagle's algorithm
on, which is the default unless RoboDK is started with `-API_NODELAY`, the second segment can wait for the
acknowledgement of the first, and `setJoints` was measured at 13 ms per call while rendering.

The C# API already coalesced its sends in `BufferedSocketAdapter` (`C#/API/Model/BufferedSocketAdapter.cs`). Its
`rec_line` still reads one byte per call, so the receive side of this document also applies to C#.

## What changed

All code is in `Python/robodk/robolink.py`, class `Robolink`.

**Receive buffer** (`_rxbuf`). `_rx_fill` makes one `recv` of whatever RoboDK has sent, at least 4 KB and more when a
larger reply is expected. `_rec_line` searches that buffer for the newline and slices the line off. `_rec_exact(n)`
slices `n` bytes off, refilling until enough has arrived. Every other `_rec_*` helper (`_rec_int`, `_rec_pose`,
`_rec_array`, `_rec_matrix`, `_rec_bytes`, `_rec_item`, `_rec_xyz`, `_rec_ptr`) is built on those two, so one buffer
serves all of them. A reply is now one system call however long it is. An empty `recv`, which means RoboDK closed the
connection or crashed, raises `ConnectionError` from any receiver instead of spinning forever.

**Send buffer** (`_txbuf`). Every `_send_*` helper appends to a bytearray through `_tx`. `_tx_flush` writes it to the
socket in one call. It is called by `_rx_fill` right before the first read of a reply, so a command and all its
parameters leave together in one segment; when 64 KB has been queued, so a large matrix or mesh is not held twice in
memory; by the `skipstatus` paths, which send a command and do not wait for a reply; and by `Disconnect`. The chunked
send loops that `_send_matrix` and `AddShape` carried for partial sends are gone, because `_tx_flush` handles a partial
`send` for every sender. The result no longer depends on Nagle's algorithm.

**Reset points.** `_rx_reset` clears both buffers and is called wherever the socket is created or closed: `Connect`,
`NewLink` and `Disconnect`. A reply of a previous connection is never served as the start of a reply of the next one,
and a command queued for a dead connection is never sent to the next one.

**Decoding.** `_rec_pose`, `_rec_array` and `_rec_matrix` used to fill a `Mat` one cell at a time in nested loops.
Values arrive column by column, so each row is now a tuple slice with a stride, wrapped in a `Mat` by `_mat_from_rows`
without the validation of `Mat.__init__`. The fixed formats are precompiled `struct.Struct` objects.

A custom `com_object` keeps working: it only needs `recv(n)` to return up to `n` bytes and `send(data)` to return the
number of bytes sent or `None`, which is what the socket API already required.

## Gains

Measured with `Python/tests/bench_api.py` against RoboDK 6.2.3 on Windows 11, Python 3.12, rendering off, as the
minimum of three interleaved runs of each configuration. Microseconds per call.

| Call | Before | After | Speedup |
|---|---|---|---|
| `RDK.Version()`, 12 byte text reply | 95 | 47 | 2.0x |
| `robot.Name()` | 69 | 45 | 1.5x |
| `RDK.getParam()`, 2000 byte text reply | 5668 | 48 | 118x |
| `RDK.ItemList()`, 35 items | 371 | 69 | 5.4x |
| `robot.Joints()` | 108 | 66 | 1.7x |
| `robot.Pose()` | 54 | 67 | within noise |
| `robot.setJoints()` | 91 | 60 | 1.5x |
| `robot.setPose()` | 126 | 126 | 1.0x |
| `robot.SolveIK_All()` | 132 | 77 | 1.7x |
| `GetPoints()`, 5000 points (120 KB in) | 4942 | 3379 | 1.5x |
| `ProjectPoints()`, 2000 points (48 KB out, 96 KB in) | 2783 | 2119 | 1.3x |

Calls of 50 to 130 µs vary by 10 to 20 µs between runs even as the minimum of three, so a single row such as `Pose`
or `setPose` says little on its own: their time is the round trip to RoboDK, which the client does not control. The
reliable gains are the text replies, which cost the same whatever their length, the item lists, the matrices, and the
commands with several parameters, which no longer pay a Nagle stall: with rendering on and without `-API_NODELAY`,
`setJoints` went from 13061 µs to 1005 µs, the remaining millisecond being RoboDK updating the robot.

What is left per call is the round trip itself. Instrumenting the socket shows about 32 µs waiting for RoboDK, 10 µs
in the `send` system call and 2 to 5 µs of Python (2.2 µs for `Pose` and `Joints`, 4.8 µs for `SolveIK_All`, measured
with an instant fake socket). The client cannot make a single call much faster than that.

## Fixed on the way

- `Robolink(skipstatus=True)` raised `AttributeError` on a plain socket: the 17 fire-and-forget paths called
  `COM.flush()`, which sockets do not have. They call `_tx_flush()` now.
- A lost connection in `_rec_bytes` or `_rec_matrix` spun at 100% CPU, and in the fixed-size receivers surfaced as
  `struct.error`. Every receiver now raises `ConnectionError`.
- A short read of a large reply, which the kernel is allowed to return, could truncate a pose or matrix.

## Found, not fixed

RoboDK 6.2.3 keeps the `skipstatus` setting per instance, not per connection. Once a connection with
`skipstatus=True` has done its handshake, RoboDK stops sending the status for set-only commands (`setPose`,
`setJoints`, ...) to every other API connection as well, even after the skipstatus connection has closed, until some
connection sends its flags again. Other connections then time out on those commands. `tests/test_api_traffic.py`
restores the flags after its skipstatus test. This was invisible before because `skipstatus=True` never reached
RoboDK. It is documented in the `skipstatus` parameter and needs a fix in RoboDK.

## Verification

- `tests/test_socket_buffers.py`, no RoboDK needed: a local socket plays RoboDK, delivers replies of every type in
  random sized pieces, closes mid reply, records that a command and its parameters arrive in one piece and that a
  reply-less command is flushed.
- `tests/test_api_traffic.py`, starts its own RoboDK: every reply type round trips with the right layout (a rotated
  pose comes back equal, each column of `SolveIK_All` reproduces the pose through `SolveFK`), 1 MB binary and 300 KB
  text parameters, 1.2 MB point clouds each way, a 216 KB mesh through `AddShape`, program generation to a file, a
  second connection on the event channel with a clean timeout, `NewLink`, `skipstatus`, a custom `com_object` and
  four threads on one connection.
- The existing robot simulation suites (`test_RobotSim6Axes` and the others) pass with the same results as before.
- Tested on Python 3.7, 3.8, 3.12 and 3.14.

## What could still be done

- **Fewer round trips, not cheaper ones.** With 2 to 5 µs of Python per call, the only way to make `Joints` or
  `Pose` noticeably faster is a protocol change: a command that returns joints and pose together, or pipelining
  several requests before reading the replies. Either needs a matching change in RoboDK.
- **Kernel timeouts.** CPython's `settimeout` polls before every socket call. A blocking socket with `SO_RCVTIMEO`
  saves 2.6 µs per round trip, about 5%, but the timeout then surfaces as a different exception on Windows than on
  Linux. Not worth it today.
- **C# receive buffer.** `rec_line` in `C#/API/RoboDK.cs` reads one byte per `Receive`. The receive side of this
  change ports directly onto `BufferedSocketAdapter`.
- **Packing large matrices.** `_send_matrix` transposes through `zip` and packs column by column. One `struct.pack`
  over a flattened sequence would shave a little off `ProjectPoints` and `AddShape`.
