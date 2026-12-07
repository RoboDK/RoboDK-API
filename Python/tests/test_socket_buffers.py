import os
import sys

# Test the robodk package in this repository, not a copy installed elsewhere (pip install -e .. makes them the same).
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import random
import socket
import struct
import threading
import time
import unittest

from robodk import robolink, robomath

# These tests need no RoboDK: a local server socket plays RoboDK and feeds scripted replies to a Robolink object.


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


if __name__ == '__main__':
    unittest.main()
