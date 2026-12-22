"""Tools for testing the API without RoboDK: a fake RoboDK that answers a few commands with the real wire format, and
communication objects that stand for the custom ones passed to Robolink(com_object=...).

Used by test_socket_buffers.py. test_api_traffic.py uses the communication objects against a real RoboDK."""
import socket
import struct
import threading
import time

try:
    from urllib.parse import urlparse
except ImportError:  # Python 2
    from urlparse import urlparse

STAT_OK = 0
STAT_WARNING_STR = 2
STAT_ERROR_STR = 3


def pack_line(text):
    return text.encode('utf-8') + b'\n'


def pack_int(value):
    return struct.pack('>i', value)


def pack_item(pointer, itemtype):
    return struct.pack('>Qi', pointer, itemtype)


def _recv_exactly(sock, nbytes):
    pieces = []
    while nbytes > 0:
        data = sock.recv(nbytes)
        if not data:
            raise EOFError('connection closed')
        pieces.append(data)
        nbytes -= len(data)
    return b''.join(pieces)


# ---- communication objects -------------------------------------------------------------------------------------------


class QueueCOM:
    """Stands for the websocket wrappers used with RoboDK for Web (WebSocketCOM): send() only queues, flush() sends
    what is queued, recv() first sends what is queued. It is not a socket: Robolink must treat it as a custom object.

    This one talks plain TCP, so it works with a real RoboDK. FrameCOM adds the messages of a websocket."""

    violations = []  # what a real wrapper would only print a warning about, or get wrong in silence

    def __init__(self):
        self._out = b''
        self._in = b''
        self._sock = None

    def connect(self, ip_port):
        host, port = ip_port
        if '://' in host:  # the address of a websocket: the port is part of it, as for RoboDK for Web
            url = urlparse(host)
            host, port = url.hostname, url.port
        self._sock = socket.create_connection((host, port), timeout=10)

    def settimeout(self, timeout):
        if self._sock is not None:
            self._sock.settimeout(timeout)

    def setsockopt(self, *args):
        pass

    def close(self):
        if self._sock is not None:
            self._sock.close()
        self._sock = None

    def send(self, data):
        self._out += data  # returns None, as the real wrappers do

    def flush(self):
        if not self._out:
            self._violation('flush() called with nothing to send')
        self._write(self._out)
        self._out = b''

    def recv(self, nbytes):
        if self._out:
            self.flush()
        if not self._in:
            self._in = self._read()
            if not self._in:
                return b''
        data, self._in = self._in[:nbytes], self._in[nbytes:]
        return data

    def _write(self, data):
        self._sock.sendall(data)

    def _read(self):
        return self._sock.recv(65536)

    def _violation(self, text):
        QueueCOM.violations.append(text)
        raise AssertionError(text)


class FrameCOM(QueueCOM):
    """QueueCOM with the messages of a websocket: each flush() is one message, and a reply is one message. RoboDK
    for Web needs a whole command in one message. A message is sent here as its length followed by its bytes.

    It is strict where the real wrappers only print a warning: asking for more bytes than the message holds,
    sending while a reply was not read to the end."""

    def flush(self):
        if self._in:
            self._violation('sending a command while %d bytes of the previous reply were not read' % len(self._in))
        QueueCOM.flush(self)

    def recv(self, nbytes):
        if self._out:
            self.flush()
        if not self._in:
            try:
                self._in = self._read()
            except EOFError:
                return b''  # the connection was closed
        if len(self._in) < nbytes:
            self._violation('recv(%d) but the message only holds %d more bytes' % (nbytes, len(self._in)))
        data, self._in = self._in[:nbytes], self._in[nbytes:]
        return data

    def _write(self, data):
        self._sock.sendall(struct.pack('>I', len(data)) + data)

    def _read(self):
        size = struct.unpack('>I', _recv_exactly(self._sock, 4))[0]
        return _recv_exactly(self._sock, size)


class ExactCOM:
    """A communication object whose recv(n) only returns once it has exactly n bytes, like an object that copies from
    a queue in memory, and whose send() sends everything and returns None. If Robolink asks it for more bytes than
    RoboDK sent, recv() waits until the timeout. MAX_SEND makes send() take only that many bytes and return the count."""

    MAX_SEND = None

    def __init__(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.calls = []

    def connect(self, ip_port):
        self._sock.connect(ip_port)

    def settimeout(self, timeout):
        self._sock.settimeout(timeout)

    def setsockopt(self, *args):
        pass

    def close(self):
        self._sock.close()

    def send(self, data):
        self.calls.append(('send', len(data)))
        if self.MAX_SEND is None:
            self._sock.sendall(data)
            return None
        data = data[:self.MAX_SEND]
        self._sock.sendall(data)
        return len(data)

    def recv(self, nbytes):
        self.calls.append(('recv', nbytes))
        try:
            return _recv_exactly(self._sock, nbytes)
        except EOFError:
            return b''


class PiecesCOM:
    """Delivers a prepared reply in pieces of at most `piece` bytes, from memory. For timing how the API puts a large
    reply together when it arrives in many small pieces."""

    def __init__(self, reply, piece=1460):
        self._reply = memoryview(reply)
        self._pos = 0
        self._piece = piece
        self.recv_calls = 0
        self.requests = set()  # the sizes recv() was asked for

    def send(self, data):
        return len(data)

    def recv(self, nbytes):
        self.recv_calls += 1
        self.requests.add(nbytes)
        end = min(self._pos + min(nbytes, self._piece), len(self._reply))
        data = bytes(self._reply[self._pos:end])
        self._pos = end
        return data

    def settimeout(self, timeout):
        pass

    def close(self):
        pass


# ---- fake RoboDK -----------------------------------------------------------------------------------------------------


class _Channel:
    """One connection, seen from the fake RoboDK. With frames=True the peer is a FrameCOM."""

    def __init__(self, conn, frames):
        self.conn = conn
        self.frames = frames
        self.buf = b''
        self.out = []
        self.close_after = False  # set by a command after which RoboDK closes the connection

    def _more(self):
        """Receives the next piece from the connection (one whole message with frames) and returns it. The caller
        puts it in the buffer: appending here would copy the buffer for every piece, which turns reading a large
        file into minutes of copying (the same reason _rec_exact of the API collects the pieces in a list)."""
        if self.frames:
            size = struct.unpack('>I', _recv_exactly(self.conn, 4))[0]
            data = _recv_exactly(self.conn, size)
        else:
            data = self.conn.recv(1 << 20)
            if not data:
                raise EOFError('connection closed')
        return data

    def read(self, nbytes):
        buf = self.buf
        if len(buf) >= nbytes:
            self.buf = buf[nbytes:]
            return buf[:nbytes]
        pieces = [buf]
        have = len(buf)
        while have < nbytes:
            data = self._more()
            pieces.append(data)
            have += len(data)
        buf = b''.join(pieces)
        self.buf = buf[nbytes:]
        return buf[:nbytes]

    def read_line(self):
        buf = self.buf
        i = buf.find(b'\n')
        if i >= 0:
            self.buf = buf[i + 1:]
            return buf[:i].decode('utf-8')
        pieces = [buf]
        while True:
            data = self._more()
            i = data.find(b'\n')
            if i >= 0:
                break
            pieces.append(data)
        pieces.append(data[:i])
        self.buf = data[i + 1:]
        return b''.join(pieces).decode('utf-8')

    def read_int(self):
        return struct.unpack('>i', self.read(4))[0]

    def read_item(self):
        return struct.unpack('>Q', self.read(8))[0]

    def write(self, data):
        self.out.append(data)

    def reply(self):
        """Sends what the command wrote, as RoboDK does when a command ends (one message with frames)."""
        data = b''.join(self.out)
        self.out = []
        if not data:
            return
        if self.frames:
            data = struct.pack('>I', len(data)) + data
        self.conn.sendall(data)


class FakeRoboDK:
    """Answers the handshake and a few commands the way RoboDK does. Each connection is served in its own thread.

    :param frames: the clients are FrameCOM objects. What each message held is then kept in `messages`.
    :param web: answer FileRecvBin as RoboDK for Web does (the file comes with the command, the connection stays open)
    """

    VERSION = '6.2.2.27040'
    FACTORY = 'RoboDK v6.2.2 (64 bit). Build: 27040. Version release date: 22-11-2026'

    def __init__(self, frames=False, web=False):
        self.frames = frames
        self.web = web
        self.skip_status = False  # RoboDK keeps this flag for all its connections
        self.files = {}  # item pointer -> bytes that FileSendBin sends
        self.stations = []  # item pointers that G_AllStn lists
        self.refuse_files = False  # FileRecvBin answers that it can not save the file
        self.commands = []  # every command received: (name, details)
        self.messages = []  # with frames: the bytes of every message received
        self.connections = 0
        self.errors = []
        self._lock = threading.Lock()
        self.srv = socket.socket()
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(5)
        self.port = self.srv.getsockname()[1]
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def close(self):
        try:
            self.srv.close()
        except OSError:
            pass

    def wait_for(self, condition, timeout=5):
        """Waits until condition() is true: what a client sent is seen here a moment later."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if condition():
                return True
            time.sleep(0.005)
        return condition()

    def names(self):
        with self._lock:
            return [name for name, _ in self.commands]

    def details(self, name):
        with self._lock:
            return [d for n, d in self.commands if n == name]

    def _accept(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        conn.settimeout(10)
        ch = _Channel(conn, self.frames)
        if self.frames:
            more = ch._more

            def more_and_keep():
                data = more()
                with self._lock:
                    self.messages.append(data)
                return data

            ch._more = more_and_keep
        try:
            while True:
                name = ch.read_line()
                handler = getattr(self, '_cmd_' + name, None)
                if handler is None:
                    raise AssertionError('The fake RoboDK received an unknown command: %r' % name)
                details = handler(ch)
                with self._lock:
                    self.commands.append((name, details))
                ch.reply()
                if ch.close_after:
                    return
                if self.frames and ch.buf:
                    raise AssertionError('%d bytes left in the message after the command %s' % (len(ch.buf), name))
        except (EOFError, socket.timeout, OSError):
            pass
        except Exception as e:  # reported by the test, a thread can not fail it
            self.errors.append('%s: %s' % (type(e).__name__, e))
        finally:
            conn.close()

    def _status(self, ch):
        ch.write(pack_int(STAT_OK))

    # ---- commands ----

    def _cmd_RDK_API(self, ch):
        n = ch.read_int()
        flags = struct.unpack('>' + str(n) + 'd', ch.read(8 * n))
        self.skip_status = n > 2 and flags[2] != 0
        ch.write(pack_line('RDK_API') + pack_int(1) + pack_int(27040))
        self._status(ch)
        return flags

    def _cmd_CMD_START(self, ch):
        flags = ch.read_line()
        bits = flags.split(' ')
        self.skip_status = len(bits) > 2 and bits[2] != '0'
        if not self.skip_status:
            ch.write(pack_line('READY'))
        return flags

    def _cmd_Version(self, ch):
        ch.write(pack_line('RoboDK') + pack_int(64) + pack_line(self.VERSION) + pack_line('22-11-2026'))
        self._status(ch)

    def _cmd_FactorySettings(self, ch):
        ch.write(pack_line(self.FACTORY))
        self._status(ch)

    def _cmd_S_Name(self, ch):
        item = ch.read_item()
        name = ch.read_line()
        if not self.skip_status:
            self._status(ch)
        return (item, name)

    def _cmd_G_AllStn(self, ch):
        ch.write(pack_int(len(self.stations)))
        for station in self.stations:
            ch.write(pack_item(station, 1))
        self._status(ch)

    def _cmd_Remove(self, ch):
        item = ch.read_item()
        if item in self.stations:
            self.stations.remove(item)
        if not self.skip_status:
            self._status(ch)
        return item

    def _cmd_Payload(self, ch):
        """Not a RoboDK command: a number of bytes, answered with a status. For commands of a chosen size."""
        size = ch.read_int()
        data = ch.read(size)
        self._status(ch)
        return data

    def _cmd_PayloadBlind(self, ch):
        """Not a RoboDK command: a number of bytes, not answered."""
        size = ch.read_int()
        return ch.read(size)

    def _cmd_FileSendBin(self, ch):
        item = ch.read_item()
        name = ch.read_line()
        data = self.files.get(item)
        if data:
            ch.write(pack_int(len(data)) + data)
            self._status(ch)
        else:
            ch.write(pack_int(0) + pack_int(STAT_WARNING_STR) + pack_line('Can not save file'))
        return (item, name)

    def _cmd_FileRecvBin(self, ch):
        name = ch.read_line()
        size = ch.read_int()
        attach_to = ch.read_item()
        load = ch.read_int()
        if self.web:
            # The file comes with the command, as a byte array. The status comes after.
            length = struct.unpack('>I', ch.read(4))[0]
            data = ch.read(length)
            self._status(ch)
            return (name, size, attach_to, load, data)

        if self.refuse_files:
            ch.write(pack_int(STAT_ERROR_STR) + pack_line('Receive binary files is not supported'))
            return (name, size, attach_to, load, None)

        # The status, then nothing but the file on this connection, then Done, then RoboDK closes it
        self._status(ch)
        ch.reply()
        data = ch.read(size)
        ch.write(pack_line('Done'))
        ch.close_after = True
        return (name, size, attach_to, load, data)
