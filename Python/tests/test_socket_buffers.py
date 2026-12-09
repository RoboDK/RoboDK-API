import os
import sys

# Test the robodk package in this repository, not a copy installed elsewhere (pip install -e .. makes them the same).
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import contextlib
import glob
import io
import random
import socket
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock

from robodk import robolink, robomath

import fake_robodk as fake

# These tests need no RoboDK: a local server socket plays RoboDK and feeds scripted replies to a Robolink object.
# The second half uses fake_robodk.py: a fake RoboDK that answers the handshake and a few commands, reached through a
# socket or through the custom communication objects that Robolink(com_object=...) accepts.


def pack_line(text):
    return text.encode('utf-8') + b'\n'


def pack_int(value):
    return struct.pack('>i', value)


def pack_doubles(values):
    return struct.pack('>' + str(len(values)) + 'd', *values)


class FakeRoboDK:
    """Accepts one connection, delivers a scripted byte stream in random sized pieces, records what it receives."""

    def __init__(self, reply, chunk_max=7, delay=0.002, close_after=True):
        self.reply = reply
        self.chunk_max = chunk_max
        self.delay = delay
        self.close_after = close_after
        self.received = []  # one entry per recv() call on the server side
        self.srv = socket.socket()
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(1)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        conn, _ = self.srv.accept()
        self.srv.close()
        conn.settimeout(5)
        try:
            data = self.reply
            rng = random.Random(1234)
            while data:
                n = rng.randint(1, self.chunk_max)
                conn.sendall(data[:n])
                data = data[n:]
                if self.delay:
                    time.sleep(self.delay)
            if self.close_after:
                conn.shutdown(socket.SHUT_WR)
            # Record whatever the client sends (used by the send coalescing tests)
            while True:
                try:
                    got = conn.recv(65536)
                except (socket.timeout, OSError):
                    break
                if not got:
                    break
                self.received.append(got)
        finally:
            conn.close()

    def connect_client(self):
        RDK = robolink.Robolink.__new__(robolink.Robolink)
        RDK._lock = threading.Lock()
        RDK.QUIT_ON_CLOSE = False
        RDK.NEW_INSTANCE = None
        RDK.CLOSE_STD_OUT = True
        RDK.COM = socket.socket()
        RDK.COM.connect(self.srv.getsockname())
        RDK.COM.settimeout(5)
        return RDK


class TestReceiveBuffer(unittest.TestCase):

    def test_replies_of_every_type_in_random_chunks(self):
        pose_values = [float(i) for i in range(16)]
        matrix_values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
        reply = b''.join([
            pack_line('Hello RoboDK'),
            pack_int(42),
            pack_doubles(pose_values),
            pack_int(2) + pack_int(3) + pack_doubles(matrix_values),
            struct.pack('>I', 11) + b'hello world',
            pack_int(3) + pack_doubles([0.5, 1.5, 2.5]),
            struct.pack('>Q', 123456789) + pack_int(robolink.ITEM_TYPE_ROBOT),
            pack_doubles([7.0, 8.0, 9.0]),
            pack_line(''),
            pack_line('last line, no trailing data'),
        ])
        server = FakeRoboDK(reply, chunk_max=5)
        RDK = server.connect_client()

        self.assertEqual(RDK._rec_line(), 'Hello RoboDK')
        self.assertEqual(RDK._rec_int(), 42)
        pose = RDK._rec_pose()
        self.assertEqual(pose.rows[0], [0.0, 4.0, 8.0, 12.0])  # column major on the wire
        self.assertEqual(pose.rows[3], [3.0, 7.0, 11.0, 15.0])
        mat = RDK._rec_matrix()
        self.assertEqual(mat.rows, [[1.0, 3.0, 5.0], [2.0, 4.0, 6.0]])
        self.assertEqual(RDK._rec_bytes(), b'hello world')
        self.assertEqual(RDK._rec_array().tolist(), [0.5, 1.5, 2.5])
        item = RDK._rec_item()
        self.assertEqual((item.item, item.type), (123456789, robolink.ITEM_TYPE_ROBOT))
        self.assertEqual(RDK._rec_xyz(), [7.0, 8.0, 9.0])
        self.assertEqual(RDK._rec_line(), '')
        self.assertEqual(RDK._rec_line(), 'last line, no trailing data')
        self.assertEqual(RDK._rxbuf, b'')  # everything consumed, nothing left over

    def test_large_reply_in_one_piece(self):
        n = 20000
        values = [float(i) for i in range(3 * n)]
        reply = pack_int(3) + pack_int(n) + pack_doubles(values) + pack_int(0)
        server = FakeRoboDK(reply, chunk_max=65536, delay=0)
        RDK = server.connect_client()
        mat = RDK._rec_matrix()
        self.assertEqual(mat.size(), (3, n))
        self.assertEqual(mat.rows[0][0], 0.0)
        self.assertEqual(mat.rows[2][n - 1], values[-1])
        self.assertEqual(RDK._rec_int(), 0)

    def test_lost_connection_raises_in_every_receiver(self):
        receivers = {
            '_rec_line': lambda r: r._rec_line(),
            '_rec_line partial': lambda r: r._rec_line(),
            '_rec_int': lambda r: r._rec_int(),
            '_rec_pose': lambda r: r._rec_pose(),
            '_rec_matrix partial': lambda r: r._rec_matrix(),
            '_rec_bytes partial': lambda r: r._rec_bytes(),
            '_rec_array partial': lambda r: r._rec_array(),
            '_rec_item partial': lambda r: r._rec_item(),
            '_rec_xyz': lambda r: r._rec_xyz(),
        }
        partial = {
            '_rec_line partial': b'abc',
            '_rec_matrix partial': pack_int(2) + pack_int(2) + b'12345678',
            '_rec_bytes partial': struct.pack('>I', 10) + b'1234',
            '_rec_array partial': pack_int(6) + b'\x00' * 20,
            '_rec_item partial': b'\x00' * 10,
        }
        for name, fn in receivers.items():
            server = FakeRoboDK(partial.get(name, b''), delay=0)
            RDK = server.connect_client()
            t0 = time.time()
            with self.assertRaises(ConnectionError, msg=name):
                fn(RDK)
            self.assertLess(time.time() - t0, 2, name + ' took too long to notice the closed connection')

    def test_disconnect_forgets_buffered_data(self):
        server = FakeRoboDK(pack_line('first') + pack_line('second'), chunk_max=65536, delay=0)
        RDK = server.connect_client()
        self.assertEqual(RDK._rec_line(), 'first')
        self.assertTrue(RDK._rxbuf or True)  # 'second' may or may not be buffered yet, both are fine
        RDK.Disconnect()
        self.assertEqual(RDK._rxbuf, b'')


class TestSendBuffer(unittest.TestCase):

    def _wait_received(self, server, min_bytes):
        deadline = time.time() + 5
        while time.time() < deadline and sum(len(r) for r in server.received) < min_bytes:
            time.sleep(0.01)
        return b''.join(server.received)

    def test_command_and_parameters_leave_as_one_send(self):
        server = FakeRoboDK(pack_int(0), chunk_max=65536, delay=0, close_after=False)
        RDK = server.connect_client()
        RDK._send_line('G_Thetas')
        RDK._send_item(77)
        RDK._send_int(3)
        RDK._send_array([1.5, 2.5])
        self.assertEqual(server.received, [])  # nothing sent yet: the command is queued
        self.assertEqual(RDK._rec_int(), 0)  # waiting for the reply flushes the queue first
        expected = pack_line('G_Thetas') + struct.pack('>Q', 77) + pack_int(3) + pack_int(2) + pack_doubles([1.5, 2.5])
        self.assertEqual(self._wait_received(server, len(expected)), expected)
        self.assertEqual(len(server.received), 1, 'the command arrived in more than one piece: %r' % server.received)
        RDK.COM.close()

    def test_flush_sends_a_command_that_awaits_no_reply(self):
        server = FakeRoboDK(b'', chunk_max=65536, delay=0, close_after=False)
        RDK = server.connect_client()
        RDK._send_line('RemoveStn')
        self.assertEqual(server.received, [])
        RDK._tx_flush()  # what the skipstatus paths do instead of waiting for a status
        self.assertEqual(self._wait_received(server, 10), pack_line('RemoveStn'))
        RDK._tx_flush()  # nothing queued: no send, no error
        RDK.COM.close()

    def test_large_payload_is_sent_without_waiting_for_a_reply(self):
        server = FakeRoboDK(b'', chunk_max=65536, delay=0, close_after=False)
        RDK = server.connect_client()
        n = 20000  # 3 x 20000 doubles = 480 KB, well above the flush threshold
        mat = robomath.Mat([[float(i), float(2 * i), float(3 * i)] for i in range(n)]).tr()
        RDK._send_line('ProjectPoints')
        RDK._send_matrix(mat)
        RDK._tx_flush()
        expected_len = len(pack_line('ProjectPoints')) + 8 + 3 * n * 8
        got = self._wait_received(server, expected_len)
        self.assertEqual(len(got), expected_len)
        self.assertEqual(got[:len(pack_line('ProjectPoints')) + 8], pack_line('ProjectPoints') + pack_int(3) + pack_int(n))
        self.assertEqual(struct.unpack('>d', got[-8:])[0], float(3 * (n - 1)))
        RDK.COM.close()

    def test_disconnect_forgets_queued_data(self):
        server = FakeRoboDK(b'', chunk_max=65536, delay=0, close_after=False)
        RDK = server.connect_client()
        RDK._send_line('Pending')
        RDK.Disconnect()  # flushes what it can, then forgets both buffers
        self.assertIsNone(RDK._txbuf)
        self.assertEqual(RDK._rxbuf, b'')


def bare_client(com):
    """A Robolink object around a communication object that is connected already (no handshake)."""
    RDK = robolink.Robolink.__new__(robolink.Robolink)
    RDK._lock = threading.Lock()
    RDK.QUIT_ON_CLOSE = False
    RDK.NEW_INSTANCE = None
    RDK.CLOSE_STD_OUT = True
    RDK.COM = com
    return RDK


class RecordingCOM:
    """Keeps every object handed to send(), so a test can see whether it was copied or passed on as it is."""

    def __init__(self, reply=b''):
        self.sent = []
        self._reply = reply

    def send(self, data):
        self.sent.append(data)
        return len(data)

    def recv(self, nbytes):
        data, self._reply = self._reply[:nbytes], self._reply[nbytes:]
        return data

    def settimeout(self, timeout):
        pass

    def close(self):
        pass


class TestRawBlocks(unittest.TestCase):
    """_tx with a large block and _rec_into: what FileSet and FileGet move the contents of a file with."""

    def test_large_block_is_passed_on_without_a_copy(self):
        com = RecordingCOM()
        RDK = bare_client(com)
        block = b'x' * robolink.Robolink._TX_FLUSH_SIZE
        RDK._tx(block)
        self.assertEqual(len(com.sent), 1, 'a large block should leave on its own')
        self.assertIs(com.sent[0], block, 'the block was copied into the queue instead of being passed on')
        self.assertIsNone(RDK._txbuf)

    def test_a_block_behind_a_header_keeps_its_place(self):
        # What FileSet does for RoboDK for Web: the command, then the contents of the file, all in order
        com = RecordingCOM()
        RDK = bare_client(com)
        RDK._send_line('FileRecvBin')
        RDK._tx(b'A' * 100000)
        RDK._tx(b'B' * 100000)
        RDK._tx_flush()
        sent = b''.join(bytes(piece) for piece in com.sent)
        self.assertEqual(sent, b'FileRecvBin\n' + b'A' * 100000 + b'B' * 100000)

    def test_rec_into_writes_the_pieces_and_keeps_the_rest(self):
        # 1 MB in pieces, followed by the status of the command: the status must stay for the next receiver
        payload = bytes(random.Random(5).getrandbits(8) for _ in range(4096)) * 256
        com = fake.PiecesCOM(payload + pack_int(0), piece=1460)
        RDK = bare_client(com)
        pieces = []
        RDK._rec_into(pieces.append, len(payload))
        self.assertEqual(b''.join(pieces), payload)
        self.assertGreater(len(pieces), 1, 'the pieces should be handed over as they arrive')
        self.assertEqual(RDK._rec_int(), 0, 'what followed the block was lost')

    def test_rec_into_from_the_buffer_only(self):
        # The whole block is already in the receive buffer: no recv() at all, and the rest stays
        com = RecordingCOM()
        RDK = bare_client(com)
        RDK._rxbuf = b'abcdef' + pack_int(7)
        pieces = []
        RDK._rec_into(pieces.append, 6)
        self.assertEqual(b''.join(pieces), b'abcdef')
        self.assertEqual(RDK._rec_int(), 7)


class TestLargeAndSlowReplies(unittest.TestCase):

    def test_large_reply_in_small_pieces_is_not_copied_for_every_piece(self):
        # 20 MB in pieces of 1460 bytes, as over a network. Adding each piece to a byte string copies 10 MB on
        # average 14000 times: 4 s on a fast computer. Joining the pieces once takes 0.01 s.
        n = 20 * 1024 * 1024
        block = bytes(random.Random(3).getrandbits(8) for _ in range(4096))
        reply = block * (n // len(block))
        com = fake.PiecesCOM(reply, piece=1460)
        RDK = bare_client(com)
        t0 = time.time()
        data = RDK._rec_exact(n)
        elapsed = time.time() - t0
        self.assertEqual(len(data), n)
        self.assertTrue(data == reply)
        self.assertEqual(RDK._rxbuf, b'')
        self.assertLess(elapsed, 1, 'a large reply in small pieces took %.1f s' % elapsed)

    def test_long_line_one_byte_at_a_time(self):
        # A custom communication object is asked for one byte at a time until the end of the line
        text = 'x' * 300000
        com = fake.PiecesCOM(fake.pack_line(text) + fake.pack_int(7), piece=1)
        RDK = bare_client(com)
        t0 = time.time()
        self.assertEqual(RDK._rec_line(), text)
        self.assertLess(time.time() - t0, 10)
        self.assertEqual(com.requests, {1})  # asked for one character at a time, never for more than is needed
        self.assertEqual(RDK._rec_int(), 7)
        self.assertEqual(max(com.requests), 4)  # then for the 4 bytes of the int, and for what was still missing

    def test_reply_resumes_after_a_timeout(self):
        # RoboDK stalls in the middle of an int, of a block of bytes and of a line. The receiver times out, and
        # the next attempt gets the whole value: what arrived before the timeout was kept.
        block = bytes(range(24))
        parts = [
            fake.pack_int(123456)[:2],
            fake.pack_int(123456)[2:] + block[:10],
            block[10:] + 'first half, '.encode('utf-8'),
            fake.pack_line('second half'),
        ]
        srv = socket.socket()
        srv.bind(('127.0.0.1', 0))
        srv.listen(1)

        def run():
            conn, _ = srv.accept()
            for part in parts:
                conn.sendall(part)
                time.sleep(0.4)
            conn.close()

        threading.Thread(target=run, daemon=True).start()
        com = socket.socket()
        com.connect(srv.getsockname())
        com.settimeout(0.1)
        RDK = bare_client(com)

        def retried(receive):
            timeouts = 0
            deadline = time.time() + 5
            while time.time() < deadline:
                try:
                    return receive(), timeouts
                except socket.timeout:
                    timeouts += 1
            self.fail('no reply')

        value, timeouts = retried(RDK._rec_int)
        self.assertEqual(value, 123456)
        self.assertGreater(timeouts, 0)
        value, timeouts = retried(lambda: RDK._rec_exact(24))
        self.assertEqual(value, block)
        self.assertGreater(timeouts, 0)
        value, timeouts = retried(RDK._rec_line)
        self.assertEqual(value, 'first half, second half')
        self.assertGreater(timeouts, 0)
        self.assertEqual(RDK._rxbuf, b'')
        srv.close()


class FakeRoboDKTestCase(unittest.TestCase):
    """Tests that connect real Robolink objects (constructor, handshake) to a fake RoboDK."""

    def setUp(self):
        fake.QueueCOM.violations = []
        self.servers = []
        self.links = []
        self.folder = tempfile.mkdtemp(prefix='rdk_buffers_')

    def tearDown(self):
        for link in self.links:
            try:
                link.Disconnect()
            except Exception:
                pass
        for server in self.servers:
            server.close()
            self.assertEqual(server.errors, [])
        self.assertEqual(fake.QueueCOM.violations, [])
        for name in os.listdir(self.folder):
            os.remove(os.path.join(self.folder, name))
        os.rmdir(self.folder)

    def server(self, **options):
        server = fake.FakeRoboDK(**options)
        self.servers.append(server)
        return server

    def link(self, server, com_object=None, skipstatus=False):
        ip = '127.0.0.1'
        if server.web:
            ip = 'ws://127.0.0.1:%d/RDKAPI-test' % server.port  # as for RoboDK for Web: the address of a websocket
        RDK = robolink.Robolink(robodk_ip=ip, port=server.port, close_std_out=True, com_object=com_object, skipstatus=skipstatus)
        self.links.append(RDK)
        return RDK

    def file(self, name, data):
        path = os.path.join(self.folder, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    @staticmethod
    def payload(nbytes, seed=5):
        rng = random.Random(seed)
        block = bytes(rng.getrandbits(8) for _ in range(1024))
        return (block * (nbytes // 1024 + 1))[:nbytes]


class TestCustomComObject(FakeRoboDKTestCase):

    def test_object_is_asked_for_exactly_what_is_needed(self):
        # An object whose recv(n) waits for n bytes: asking for more than RoboDK sent would time out
        server = self.server()
        RDK = self.link(server, com_object=fake.ExactCOM)
        self.assertEqual(RDK.Version(), server.VERSION)
        calls = RDK.COM.calls
        self.assertEqual(sorted(set(n for op, n in calls if op == 'recv')), [1, 4])  # a character of a line, or an int
        self.assertEqual(len([1 for op, n in calls if op == 'send']), 2)  # the handshake and Version: one send each

    def test_send_that_returns_none_sends_a_large_command_whole(self):
        server = self.server()
        RDK = self.link(server, com_object=fake.ExactCOM)
        data = self.payload(200000)
        RDK._send_line('Payload')
        RDK._send_int(len(data))
        RDK._tx(data)
        self.assertEqual(RDK._rec_int(), 0)
        self.assertTrue(server.details('Payload') == [data])

    def test_send_that_takes_part_of_the_data_is_called_again(self):
        class PartialCOM(fake.ExactCOM):
            MAX_SEND = 1000

        server = self.server()
        RDK = self.link(server, com_object=PartialCOM)
        data = self.payload(200000)
        RDK._send_line('Payload')
        RDK._send_int(len(data))
        RDK._tx(data)
        self.assertEqual(RDK._rec_int(), 0)
        self.assertTrue(server.details('Payload') == [data])

    def test_queueing_object_gets_one_message_per_command(self):
        # What RoboDK for Web needs from a websocket wrapper: the handshake, a command with no reply, a command
        # with a reply and a command left queued at Disconnect are one message each, sent when they should be.
        server = self.server(frames=True, web=True)
        RDK = self.link(server, com_object=fake.FrameCOM, skipstatus=True)
        self.assertTrue(server.wait_for(lambda: len(server.messages) == 1), 'the handshake was not sent')
        self.assertEqual(server.messages[0], b'CMD_START\n1 0 1\n')

        item = robolink.Item(RDK, 1234, robolink.ITEM_TYPE_FRAME)
        item.setName('Renamed')  # no reply with skipstatus: it must leave now, not with the next command
        self.assertTrue(server.wait_for(lambda: len(server.messages) == 2), 'a command with no reply was not sent')
        self.assertEqual(server.details('S_Name'), [(1234, 'Renamed')])

        self.assertEqual(RDK.Version(), server.VERSION)
        self.assertEqual(len(server.messages), 3)

        RDK._send_line('PayloadBlind')
        RDK._send_int(3)
        RDK._tx(b'abc')
        RDK.Disconnect()
        self.assertTrue(server.wait_for(lambda: len(server.messages) == 4), 'a queued command was lost at Disconnect')
        self.assertEqual(server.messages[3], b'PayloadBlind\n' + fake.pack_int(3) + b'abc')
        RDK.Disconnect()  # nothing queued: the object is not asked to send

    def test_skipstatus_handshake_has_a_reply_unless_web(self):
        # RoboDK desktop does not answer a command that arrives right behind a handshake with no reply
        server = self.server()
        RDK = self.link(server, skipstatus=True)
        self.assertEqual(server.names(), ['RDK_API'])
        self.assertEqual(server.details('RDK_API')[0][2], 1.0)  # the skipstatus flag
        robolink.Item(RDK, 1234, robolink.ITEM_TYPE_FRAME).setName('Renamed')  # no reply, and none awaited
        self.assertEqual(RDK.Version(), server.VERSION)
        self.assertEqual(server.details('S_Name'), [(1234, 'Renamed')])

    def test_commands_around_the_flush_size_are_one_message(self):
        server = self.server(frames=True, web=True)
        RDK = self.link(server, com_object=fake.FrameCOM, skipstatus=True)
        count = 1
        for total in (RDK._TX_FLUSH_SIZE - 1, RDK._TX_FLUSH_SIZE, RDK._TX_FLUSH_SIZE + 1, 200000):
            for command in ('Payload', 'PayloadBlind'):
                data = self.payload(total - len(command) - 1 - 4, seed=total)
                RDK._send_line(command)
                RDK._send_int(len(data))
                RDK._tx(data)
                if command == 'Payload':
                    self.assertEqual(RDK._rec_int(), 0)
                else:
                    RDK._tx_flush()
                count += 1
                self.assertTrue(server.wait_for(lambda: len(server.messages) == count), '%s of %d bytes' % (command, total))
                self.assertEqual(len(server.messages[-1]), total)
                self.assertTrue(server.details(command)[-1] == data)


class TestFileTransfer(FakeRoboDKTestCase):

    # How to reach the fake RoboDK: (name, communication object, skipstatus, fake RoboDK options)
    DESKTOP = [
        ('socket', None, False, {}),
        ('custom object', fake.ExactCOM, False, {}),
    ]
    ALL = DESKTOP + [('websocket', fake.FrameCOM, True, {'frames': True, 'web': True})]

    def test_factory_settings(self):
        server = self.server()
        RDK = self.link(server)
        self.assertEqual(RDK.FactorySettings(), server.FACTORY)
        self.assertEqual(RDK.Version(), server.VERSION)

    def test_file_get(self):
        data = self.payload(300000)
        for name, com_object, skipstatus, options in self.ALL:
            with self.subTest(name):
                server = self.server(**options)
                server.files[0] = data
                server.files[77] = data[:5000]
                RDK = self.link(server, com_object, skipstatus)
                path = os.path.join(self.folder, 'Station.rdk')
                self.assertTrue(RDK.FileGet(path))
                with open(path, 'rb') as f:
                    self.assertTrue(f.read() == data)
                # An item, and a name that tells the format
                path = os.path.join(self.folder, 'local name.bin')
                self.assertTrue(RDK.FileGet(path, robolink.Item(RDK, 77, robolink.ITEM_TYPE_OBJECT), 'part.stl'))
                with open(path, 'rb') as f:
                    self.assertTrue(f.read() == data[:5000])
                self.assertEqual(server.details('FileSendBin'), [(0, 'Station.rdk'), (77, 'part.stl')])
                self.assertEqual(RDK.Version(), server.VERSION)

    def test_file_get_that_robodk_can_not_save(self):
        for name, com_object, skipstatus, options in self.ALL:
            with self.subTest(name):
                server = self.server(**options)
                RDK = self.link(server, com_object, skipstatus)
                path = os.path.join(self.folder, 'none.rdk')
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertFalse(RDK.FileGet(path))
                self.assertIn('Can not save file', out.getvalue())
                self.assertFalse(os.path.exists(path), 'a file was created though nothing was received')
                self.assertEqual(RDK.Version(), server.VERSION)

    def test_file_set_desktop(self):
        data = self.payload(300000)
        path = self.file('Station.rdk', data)
        for name, com_object, skipstatus, options in self.DESKTOP:
            with self.subTest(name):
                server = self.server(**options)
                server.stations = [11, 12]
                RDK = self.link(server, com_object, skipstatus)
                self.assertTrue(RDK.FileSet(path))
                # The open stations are closed first, then the file is sent, then RoboDK closes the connection
                self.assertEqual(server.names(), ['RDK_API', 'G_AllStn', 'Remove', 'Remove', 'FileRecvBin', 'RDK_API'])
                self.assertEqual(server.stations, [])
                self.assertTrue(server.details('FileRecvBin') == [('', len(data), 0, 1, data)])
                self.assertEqual(server.connections, 2)
                self.assertEqual(RDK.Version(), server.VERSION)  # on the new connection

    def test_file_set_options(self):
        data = self.payload(70000)
        server = self.server()
        server.stations = [11]
        RDK = self.link(server)
        # A station with close_stations=False: nothing is closed
        self.assertTrue(RDK.FileSet(self.file('Keep.rdk', data), close_stations=False))
        # Not a station: nothing is closed either. Saved as path_remote, not loaded, with an item to attach to.
        parent = robolink.Item(RDK, 55, robolink.ITEM_TYPE_FRAME)
        self.assertTrue(RDK.FileSet(self.file('part.stl', data[:100]), 'C:/Temp/part.stl', False, parent))
        self.assertEqual(server.names(), ['RDK_API', 'FileRecvBin', 'RDK_API', 'FileRecvBin', 'RDK_API'])
        self.assertEqual(server.stations, [11])
        self.assertTrue(server.details('FileRecvBin') == [('', len(data), 0, 1, data), ('C:/Temp/part.stl', 100, 55, 0, data[:100])])

    def test_file_set_refused_sends_no_file(self):
        server = self.server()
        server.refuse_files = True
        RDK = self.link(server)
        with self.assertRaises(Exception) as raised:
            RDK.FileSet(self.file('part.stl', self.payload(5000)), 'C:/Temp/part.stl')
        self.assertIn('not supported', str(raised.exception))
        # The file was not sent after the refusal: RoboDK would take its bytes for commands
        self.assertEqual(RDK.Version(), server.VERSION)
        self.assertEqual(server.names(), ['RDK_API', 'FileRecvBin', 'Version'])

    def test_file_set_checks_the_file_before_sending_anything(self):
        server = self.server()
        server.stations = [11]
        RDK = self.link(server)
        with self.assertRaises(OSError):
            RDK.FileSet(os.path.join(self.folder, 'missing.rdk'))
        with self.assertRaises(ValueError):
            RDK.FileSet(self.file('empty.rdk', b''))  # RoboDK desktop never answers for an empty file
        with self.assertRaises(ValueError):
            RDK.FileSet(self.file('part.stl', b'solid'))  # not a station: RoboDK desktop needs to know where to save it
        path = self.file('huge.rdk', b'abc')
        with mock.patch('os.path.getsize', return_value=2**31):
            with self.assertRaises(ValueError):
                RDK.FileSet(path)
        self.assertEqual(RDK.Version(), server.VERSION)
        self.assertEqual(server.names(), ['RDK_API', 'Version'])  # no station was closed, nothing was sent
        self.assertIsNone(RDK._txbuf)

    def test_file_set_web_is_one_message(self):
        data = self.payload(300000)
        server = self.server(frames=True, web=True)
        server.stations = [11]
        RDK = self.link(server, fake.FrameCOM, skipstatus=True)
        self.assertTrue(RDK._is_web())
        self.assertTrue(RDK.FileSet(self.file('Station.rdk', data)))
        # Handshake, list of stations, close one station, the file: one message each, on the same connection
        self.assertEqual(server.names(), ['CMD_START', 'G_AllStn', 'Remove', 'FileRecvBin'])
        self.assertEqual(len(server.messages), 4)
        header = b'FileRecvBin\nStation.rdk\n' + fake.pack_int(len(data)) + struct.pack('>Q', 0) + fake.pack_int(1)
        self.assertTrue(server.messages[3] == header + struct.pack('>I', len(data)) + data)
        self.assertEqual(server.connections, 1)
        # An empty file can be sent to RoboDK for Web, and a name can be given
        self.assertTrue(RDK.FileSet(self.file('empty.txt', b''), 'notes.txt', load_file=False))
        self.assertTrue(server.details('FileRecvBin')[-1] == ('notes.txt', 0, 0, 0, b''))
        self.assertEqual(RDK.Version(), server.VERSION)

    def test_file_set_remote_and_file_get_remote(self):
        data = self.payload(150000)
        pattern = os.path.join(tempfile.gettempdir(), 'RoboDK-Station-*.rdk')
        before = sorted(glob.glob(pattern))
        local = self.server()
        remote = self.server()
        RDK = self.link(local)

        # This RoboDK -> the other one. Robolink(ip) uses the default port: point it at the other fake RoboDK.
        local.files[0] = data
        remote.stations = [21]
        with mock.patch.dict(os.environ, {'ROBODK_API_PORT': str(remote.port)}):
            other = RDK.FileSetRemote('127.0.0.1')
        self.links.append(other)
        self.assertEqual(other.PORT, remote.port)
        self.assertEqual(remote.names(), ['RDK_API', 'G_AllStn', 'Remove', 'FileRecvBin', 'RDK_API'])
        self.assertTrue(remote.details('FileRecvBin') == [('', len(data), 0, 1, data)])
        self.assertEqual(other.Version(), remote.VERSION)

        # The other RoboDK -> this one, which keeps its stations open
        remote.files[0] = data[::-1]
        local.stations = [31]
        with mock.patch.dict(os.environ, {'ROBODK_API_PORT': str(remote.port)}):
            self.assertTrue(RDK.FileGetRemote('127.0.0.1'))
        self.assertTrue(local.details('FileRecvBin') == [('', len(data), 0, 1, data[::-1])])
        self.assertEqual(local.stations, [31])
        self.assertNotIn('G_AllStn', local.names())
        self.assertEqual(RDK.Version(), local.VERSION)
        self.assertEqual(sorted(glob.glob(pattern)), before, 'a temporary station file was left behind')


if __name__ == '__main__':
    unittest.main()
