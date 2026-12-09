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

**Receive buffer** (`_rxbuf`). `_rx_recv` makes one `recv` of whatever RoboDK has sent: at least 4 KB is asked for,
more when a larger reply is expected, 1 MB at most. `_rec_line` searches that data for the newline and slices the line
off. `_rec_exact(n)` slices `n` bytes off, receiving again until enough has arrived. Every other `_rec_*` helper
(`_rec_int`, `_rec_pose`, `_rec_array`, `_rec_matrix`, `_rec_bytes`, `_rec_item`, `_rec_xyz`, `_rec_ptr`) is built on
those two, so one buffer serves all of them. A reply is now one system call however long it is. A reply that comes in
many pieces, as a large one does over a network, is put together once at the end and not copied for every piece. An
empty `recv`, which means RoboDK closed the connection or crashed, raises `ConnectionError` from any receiver instead
of spinning forever. A timeout in the middle of a value keeps what has arrived, so the same receiver can be called again.

**Send buffer** (`_txbuf`). Every `_send_*` helper appends to a bytearray through `_tx`. `_tx_push` hands it to the
socket in one `send`, and goes on from where a partial `send` stopped. It is called by `_rx_recv` right before the
first read of a reply, so a command and all its parameters leave together in one segment, and when 64 KB has been
queued, so a large matrix or mesh is not held twice in memory. `_tx_flush` is `_tx_push` for a command that has no
reply: the `skipstatus` paths and `Disconnect` call it. The chunked send loops that `_send_matrix` and `AddShape`
carried for partial sends are gone. The result no longer depends on Nagle's algorithm.

**Reset points.** `_rx_reset` clears both buffers and is called wherever the socket is created or closed: `Connect`,
`NewLink` and `Disconnect`. A reply of a previous connection is never served as the start of a reply of the next one,
and a command queued for a dead connection is never sent to the next one.

**Decoding.** `_rec_pose`, `_rec_array` and `_rec_matrix` used to fill a `Mat` one cell at a time in nested loops.
Values arrive column by column, so each row is now a tuple slice with a stride, wrapped in a `Mat` by `_mat_from_rows`
without the validation of `Mat.__init__`. The fixed formats are precompiled `struct.Struct` objects.

## Custom communication objects

`Robolink(com_object=SomeClass)` replaces the socket with an object of your own, for example a wrapper around a
websocket to reach RoboDK for Web. Only a real socket (`socket.socket` or a subclass) is read ahead. Any other object
is used exactly as it was before the buffers existed, because such objects were written for that:

| Method | What Robolink expects |
|---|---|
| `SomeClass()` | Created without arguments, once per connection. |
| `connect((ip, port))` | `ip` is the `robodk_ip` given to `Robolink`, for example the address of a websocket. |
| `settimeout(seconds)` | May be called before `connect`. |
| `send(data)` | Takes all the data. It may send it or only queue it. The return value may be `None`. |
| `recv(nbytes)` | Asked for exactly the bytes still needed: one byte at a time for text, the size of the value otherwise. If `send` queues, `recv` first sends what is queued. |
| `flush()` | Optional. Sends what `send` queued. Called after a command that has no reply (`skipstatus`) and by `Disconnect`, and only if `send` was called since the last `recv` or `flush`. |
| `close()` | |
| `setsockopt(...)` | Only called with `-API_NODELAY`. |

An object that queues in `send` therefore sends one message per command, which is what RoboDK for Web needs: the
command and its parameters are handed over in one `send`, and the message leaves at the following `recv` or `flush`.

## Extending the API

A new command is added the same way whether it goes in `robolink.py` or in a subclass of `Robolink` kept in your own
project:

```python
class Robolink_ext(Robolink):

    def ItemNameUpper(self, item):
        with self._lock:                  # one command at a time on the connection
            self._check_connection()
            self._send_line('G_Name')     # the command, then its parameters
            self._send_item(item)
            name = self._rec_line()       # the reply, then the status
            self._check_status()
            return name.upper()
```

The rule: **build the command with the `_send_*` helpers and read the reply with the `_rec_*` helpers and
`_check_status`. Never call `self.COM.send`, `self.COM.recv` or `self.COM.flush`.** A method written this way works
on a socket and on a custom communication object without knowing which one it has.

- Raw bytes, such as the contents of a file, go out through `self._tx(data)` and come in through
  `self._rec_exact(nbytes)`. A block of at least 64 KB handed to `_tx` is passed straight to the connection
  instead of being copied into the queue, so sending a file costs no copy of its contents.
- Something large that is not kept in memory, such as a file being saved, comes in through
  `self._rec_into(write, nbytes)`: it hands each piece to `write` as it arrives instead of returning the whole.
  Unlike the other receivers it cannot be resumed, because what it has written is gone from the connection.
- A command that has no reply ends with `self._tx_flush()`. Otherwise it waits in the buffer for the next command.
- `self.COM.settimeout(...)` around a slow reply is fine: it does not move data.
- Code that replaces `self.COM` with another connection calls `self._rx_reset()`.

Code that mixes the helpers with `self.COM.send` or `self.COM.recv` worked before robodk 6.1.1 and does not any more.
Bytes sent directly overtake the command still waiting in the send buffer, and bytes received directly miss the ones
already in the receive buffer. The usual case is a subclass with its own `FileSet` and `FileGet`: delete those two
methods, `Robolink` has them now (see below), or rewrite them with `_tx` and `_rec_exact`.

## Files through the API

`FileSet`, `FileGet`, `FileSetRemote`, `FileGetRemote` and `FactorySettings` used to live in such subclasses. They are
part of `Robolink` now, written with the helpers only, and serve as the worked example of the rule above.

- `FileGet(path_local, item, name)` asks RoboDK for a station or an item as a file. RoboDK chooses the format from
  the extension of `name`, which defaults to the name of the local file. RoboDK 6.2.2 does not save anything when the
  name has no extension.
- `FileSet(path_local, path_remote, load_file, attach_to, close_stations)` sends a file. RoboDK desktop answers the
  command, receives the file, replies `Done` and closes the connection, so `FileSet` connects again (the new
  connection is opened before the old one is closed). RoboDK for Web takes the command and the file as one message
  and keeps the connection. `Robolink` tells the two apart by `robodk_ip`: an address that starts with `ws://` or
  `wss://` is RoboDK for Web.
- When the file is a station, `FileSet` first closes the stations that are open in the RoboDK that receives it,
  without saving them, as the subclasses did. `close_stations=False` keeps them.
- RoboDK desktop saves the file as `path_remote` on its own computer. Without it the file is saved as a temporary
  station, so `FileSet` refuses to send anything else than a station without a `path_remote`. It also refuses an
  empty file, which RoboDK desktop never acknowledges.

### What is different on RoboDK for Web

Measured against a live browser tab, and explained by RoboDK's own `FileReadBin`:

- **A success means received, not loaded.** RoboDK answers `STAT_OK` before it writes the file and before it loads
  it, then loads it from a timer. Nothing in the reply says whether the load worked. Watch the station if you need
  to know. A station file replaces the station, often with items of the same names, so compare the whole item list
  and the station name, not just the names that appeared.
- **`attach_to` is ignored.** The browser build picks the parent from the mouse cursor, and that lookup is compiled
  out there, so the item sent over the wire is dropped.
- **The browser tab has to stay visible.** See below.
- A load takes a moment after the reply: about 1 s for a station and about 2 s for an object on a local connection.

## Gains

Measured per call against a live RoboDK, for every kind of API call, in [api-benchmarks.md](api-benchmarks.md).
The headline numbers are below; that document has the full table and how to re-run it.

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

On macOS the same benchmark gives the following, against RoboDK 6.2.2 on macOS 27.2 (Apple M5 Pro), Python 3.14,
rendering off, as the minimum of three interleaved runs of the version before the buffers and of the version with
them. The robot is the one of `tests/Robot_2TCP.rdk`, not the one of the table above. Microseconds per call.

| Call | Before | After | Speedup |
|---|---|---|---|
| `RDK.Version()`, 12 byte text reply | 59 | 29 | 2.0x |
| `robot.Name()` | 56 | 27 | 2.0x |
| `RDK.getParam()`, 2000 byte text reply | 1496 | 31 | 48x |
| `RDK.ItemList()`, 35 items | 122 | 48 | 2.5x |
| `robot.Joints()` | 39 | 29 | 1.4x |
| `robot.Pose()` | 38 | 29 | 1.3x |
| `robot.setJoints()` | 40 | 32 | 1.2x |
| `robot.setPose()` | 212 | 196 | 1.1x |
| `robot.SolveIK_All()` | 50 | 41 | 1.2x |
| `GetPoints()`, 5000 points (120 KB in) | 1548 | 1062 | 1.5x |
| `ProjectPoints()`, 2000 points (48 KB out, 96 KB in) | 963 | 766 | 1.3x |

A system call costs less on macOS than on Windows, so the text replies gain less (48x instead of 118x) and the round
trip is shorter to begin with. There is no Nagle stall to remove on macOS: with rendering on, `setJoints` takes 2.7 ms
before and after, with and without `-API_NODELAY`, which is RoboDK updating the robot. With `-API_NODELAY` the
commands with several parameters (`Joints`, `Pose`, `setJoints`, `SolveIK_All`) are within 6% of each other before
and after; the text replies, the item list and the matrices keep the gains of the table.

What is left per call is the round trip itself. Instrumenting the socket shows about 32 µs waiting for RoboDK, 10 µs
in the `send` system call and 2 to 5 µs of Python (2.2 µs for `Pose` and `Joints`, 4.8 µs for `SolveIK_All`, measured
with an instant fake socket). The client cannot make a single call much faster than that.

## Fixed on the way

- `Robolink(skipstatus=True)` raised `AttributeError` on a plain socket: the 17 fire-and-forget paths called
  `COM.flush()`, which sockets do not have. They call `_tx_flush()` now.
- A lost connection in `_rec_bytes` or `_rec_matrix` spun at 100% CPU, and in the fixed-size receivers surfaced as
  `struct.error`. Every receiver now raises `ConnectionError`.
- A short read of a large reply, which the kernel is allowed to return, could truncate a pose or matrix.
- `Robolink(skipstatus=True)` on RoboDK desktop lost its first command: the handshake used with `skipstatus` has no
  reply, and RoboDK 6.2.2 does not answer a command that arrives right behind it (0 of 10 attempts answered, 10 of 10
  when the command was held back 50 ms). Desktop connections now use the regular handshake, which carries the
  `skipstatus` flag too and is answered. The handshake with no reply is kept for RoboDK for Web.
- `NewLink` closed the previous connection before the new one was open. With `-EXIT_LAST_COM` that is the moment
  RoboDK quits.

## Found, not fixed

These are in RoboDK, not in the API.

- RoboDK 6.2.3 keeps the `skipstatus` setting per instance, not per connection. Once a connection with
  `skipstatus=True` has done its handshake, RoboDK stops sending the status for set-only commands (`setPose`,
  `setJoints`, ...) to every other API connection as well, even after the skipstatus connection has closed, until some
  connection sends its flags again. Other connections then time out on those commands. `tests/test_api_traffic.py`
  restores the flags after its skipstatus tests. This was invisible before because `skipstatus=True` never reached
  RoboDK. It is documented in the `skipstatus` parameter.
- After RoboDK desktop has received a file (`FileSet`), an instance started with `-EXIT_LAST_COM` no longer quits when
  its last API connection closes (RoboDK 6.2.2 on macOS, still running 8 s after the last `Disconnect`).
- RoboDK desktop only accepts the items of the active station. After `FileSet` has loaded a station next to the open
  one, items of the first station are refused as invalid until `setActiveStation` makes it active again.
- A file sent without `path_remote` that is not a station is saved as a `.rdk` and RoboDK does not answer for the
  60 s that `FileSet` waits. `FileSet` now refuses that case before sending.

### RoboDK for Web stops running when its tab is not visible

This one costs hours if you do not know it, so it is worth stating plainly: **the browser tab running RoboDK for Web
must stay visible while a script drives it.** A hidden tab stops answering the API within about a minute, and the
script then blocks until it times out. Bringing the tab back to the front makes the whole backlog run at once.

The cause is the browser, not the API. RoboDK for Web is Qt for WebAssembly, single threaded and without Asyncify.
Its event loop is scheduled by `requestAnimationFrame` and its timers by `setTimeout`. A browser suspends
`requestAnimationFrame` entirely for a hidden tab and clamps `setTimeout` to one second, then to once a minute after
a few minutes. Nothing in the page re-pumps it, so commands that need an event loop pass never finish and the timer
that loads a received file never fires. The relay server makes it look permanent: it marks the instance busy when it
forwards a command and clears that only when RoboDK answers, with no timeout, so every later request queues behind
the one that stalled.

Two consequences for a script: give the connection a real timeout so a stalled tab raises instead of hanging
forever, and do not trust a `FileSet` that reports success while the tab was hidden.

## Verification

- `tests/test_socket_buffers.py`, no RoboDK needed. A local socket plays RoboDK: it delivers replies of every type in
  random sized pieces, closes mid reply, stalls mid value past the timeout, and records that a command and its
  parameters arrive in one piece and that a reply-less command is flushed. A 20 MB reply in 1460 byte pieces must be
  put together in under a second (0.008 s; 3.95 s when every piece was appended to a byte string).
  `tests/fake_robodk.py` adds a fake RoboDK that answers the handshake and the file commands with the real layouts,
  desktop and web, and three communication objects: one whose `recv(n)` waits for exactly `n` bytes, one that queues
  like a websocket wrapper and fails where the real ones only print a warning (more bytes asked for than the message
  holds, a `flush` with nothing queued, a command split over two messages), and one that returns short counts from
  `send`. The five file functions run on a socket and on these objects.
- `tests/test_api_traffic.py`, starts its own RoboDK: every reply type round trips with the right layout (a rotated
  pose comes back equal, each column of `SolveIK_All` reproduces the pose through `SolveFK`), 1 MB binary and 300 KB
  text parameters, 1.2 MB point clouds each way, a 216 KB mesh through `AddShape`, program generation to a file,
  `FileGet` and `FileSet` of a station and of a robot, a second connection on the event channel with a clean timeout,
  `NewLink`, `skipstatus`, a custom `com_object` and four threads on one connection. A second class repeats the
  traffic through the queueing object with `skipstatus=True`, on a RoboDK of its own. The station comes from the
  tests folder, so the suite does not depend on the robot library of the platform. Set `ROBODK_BIN` to test a RoboDK
  that is not installed.
- The existing robot simulation suites (`test_RobotSim6Axes` and the others) pass with the same results as before.
- Tested on Windows 11 with Python 3.7, 3.8, 3.12 and 3.14, and on macOS 27.2 (Apple silicon) with Python 3.9 and
  3.14 against RoboDK 6.2.2.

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
