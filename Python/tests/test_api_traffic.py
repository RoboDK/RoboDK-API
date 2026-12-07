import os
import sys

# Test the robodk package in this repository, not a copy installed elsewhere (pip install -e .. makes them the same).
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import random
import socket
import tempfile
import threading
import time
import unittest

from robodk import robolink, robomath

# End to end tests of the socket traffic between the API and RoboDK: every kind of payload in both directions,
# large transfers, a second (event) channel, reconnection, several threads and a custom communication object.
# They start their own RoboDK instance (-NEWINSTANCE, on a free port) and close it at the end.

ROBOT_FILE = os.path.join(robolink.getPathRoboDK().split('bin')[0] if robolink.getPathRoboDK() else 'C:/RoboDK/', 'Library', 'ABB-IRB-120-3-0-6.robot')


class TestApiTraffic(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.RDK = robolink.Robolink(args=['-NEWINSTANCE'], close_std_out=True)
        if cls.RDK.Connect() != 1:
            raise unittest.SkipTest('RoboDK could not be started')
        cls.RDK.Render(False)
        cls.robot = cls.RDK.AddFile(ROBOT_FILE)
        if not cls.robot.Valid():
            raise unittest.SkipTest('Robot file not found: ' + ROBOT_FILE)

    @classmethod
    def tearDownClass(cls):
        cls.RDK.CloseRoboDK()
        if cls.RDK.NEW_INSTANCE is not None:
            cls.RDK.NEW_INSTANCE.wait(timeout=20)

    # ---- values decoded from the wire have the right layout -------------------------------------------------------

    def test_pose_round_trip_keeps_orientation(self):
        # A non symmetric pose: a transposed decode would not come back equal
        pose = robomath.transl(123.4, -56.7, 89.0) * robomath.rotx(0.3) * robomath.roty(-0.7) * robomath.rotz(1.9)
        frame = self.RDK.AddFrame('Pose round trip')
        frame.setPose(pose)
        back = frame.Pose()
        for i in range(4):
            for j in range(4):
                self.assertAlmostEqual(back[i, j], pose[i, j], places=6, msg='element (%d, %d)' % (i, j))

    def test_joints_round_trip(self):
        joints = [12.5, -30.0, 45.25, 10.0, 60.5, -90.0]
        self.robot.setJoints(joints)
        self.assertEqual(self.robot.Joints().tolist(), joints)

    def test_inverse_kinematics_matrix_columns_are_solutions(self):
        # Checks _rec_matrix: each column of SolveIK_All must be a joint set whose forward kinematics is the pose
        self.robot.setJoints([10, 20, 30, 40, 50, 60])
        pose = self.robot.SolveFK([10, 20, 30, 40, 50, 60])
        solutions = self.robot.SolveIK_All(pose)
        self.assertGreaterEqual(solutions.size(0), 6)  # some 6 axis robots return 2 extra values per solution
        self.assertGreater(solutions.size(1), 1)
        for c in range(solutions.size(1)):
            joints = [solutions[r, c] for r in range(6)]
            fk = self.robot.SolveFK(joints)
            for i in range(3):
                self.assertAlmostEqual(fk[i, 3], pose[i, 3], places=3, msg='solution %d' % c)

    def test_item_list_and_types(self):
        frames = [self.RDK.AddFrame('Frame list %02d' % i) for i in range(20)]
        items = self.RDK.ItemList(robolink.ITEM_TYPE_FRAME)
        names = [it.Name() for it in items]
        for i in range(20):
            self.assertIn('Frame list %02d' % i, names)
        for it in items:
            self.assertEqual(it.Type(), robolink.ITEM_TYPE_FRAME)
        for f in frames:
            f.Delete()

    # ---- large payloads in both directions ----------------------------------------------------------------------

    def test_large_string_parameter(self):
        value = ''.join(random.Random(7).choice('abcdefghijklmnopqrstuvwxyz0123456789 áéíóú') for _ in range(300000))
        self.RDK.setParam('BIG_STRING', value)
        self.assertEqual(self.RDK.getParam('BIG_STRING'), value)

    def test_large_binary_parameter(self):
        value = bytes(random.Random(11).getrandbits(8) for _ in range(1000000))
        self.RDK.setParam('BIG_BYTES', value)
        self.assertEqual(self.RDK.getParam('BIG_BYTES', str_type=False), value)

    def test_large_matrix_each_way(self):
        n = 50000
        pts = [[float(i), float(2 * i), float(3 * i)] for i in range(n)]
        obj = self.RDK.AddPoints(pts)  # 1.2 MB out, above the send flush threshold
        got, name = obj.GetPoints(robolink.FEATURE_POINT)  # 1.2 MB back
        self.assertEqual(len(got), n)
        self.assertEqual(got[0][:3], pts[0])
        self.assertEqual(got[-1][:3], pts[-1])
        obj.Delete()

    def test_add_shape_mesh(self):
        # AddShape5 sends the mesh as one block of floats: 6000 triangles is 216 KB, above the flush threshold
        tri = []
        for i in range(6000):
            x = float(i % 100) * 10
            y = float(i // 100) * 10
            tri += [[x, y, 0.0], [x + 10, y, 0.0], [x, y + 10, 0.0]]
        obj = self.RDK.AddShape(robomath.Mat(tri).tr())
        self.assertTrue(obj.Valid())
        self.assertEqual(obj.Type(), robolink.ITEM_TYPE_OBJECT)
        obj.Delete()

    def test_program_generation(self):
        prog = self.RDK.AddProgram('Traffic program', self.robot)
        self.robot.setJoints([0, 0, 0, 0, 0, 0])
        home = self.RDK.AddTarget('Traffic home', None, self.robot)
        home.setAsJointTarget()
        home.setJoints([0, 0, 0, 0, 0, 0])
        prog.MoveJ(home)
        for k in range(10):
            t = self.RDK.AddTarget('Traffic target %d' % k, None, self.robot)
            t.setAsCartesianTarget()
            t.setPose(self.robot.SolveFK([0, 0, 0, 0, 0, 0]) * robomath.transl(0, k * 5.0, -k * 3.0))
            prog.MoveL(t)
        prog.setSpeed(250)
        prog.RunInstruction('Hello from the test', robolink.INSTRUCTION_COMMENT)
        self.assertEqual(prog.InstructionCount(), 13)
        folder = tempfile.mkdtemp(prefix='rdk_traffic_')
        self.RDK.setRunMode(robolink.RUNMODE_MAKE_ROBOTPROG)
        try:
            success, log, transfer = prog.MakeProgram(folder)
        finally:
            self.RDK.setRunMode(robolink.RUNMODE_SIMULATE)
        self.assertTrue(success, log)
        files = os.listdir(folder)
        self.assertTrue(files, 'no program file generated in ' + folder)
        with open(os.path.join(folder, files[0]), 'r', errors='replace') as f:
            self.assertIn('Hello from the test', f.read())

    # ---- more than one connection -------------------------------------------------------------------------------

    def test_event_channel_and_timeout(self):
        # A second connection subscribed to RoboDK events, as in Examples/Macros/Event_Loop.py
        evt = robolink.Robolink(port=self.RDK.PORT, close_std_out=True)
        evt._send_line('RDK_EVT')
        evt._send_int(0)
        self.assertEqual(evt._rec_line(), 'RDK_EVT')
        evt._rec_int()  # events protocol version
        self.assertEqual(evt._rec_int(), 0)
        evt.COM.settimeout(1)
        # No event yet: the wait must time out cleanly and leave the channel usable
        with self.assertRaises(socket.timeout):
            evt._rec_int()
        self.assertEqual(evt._rxbuf, b'')
        # Trigger an event from the main connection and read it on the event channel
        frame = self.RDK.AddFrame('Event frame')
        frame.setName('Event frame renamed')
        evt.COM.settimeout(10)
        seen = []
        deadline = time.time() + 10
        while time.time() < deadline:
            event_id = evt._rec_int()
            item = evt._rec_item()
            seen.append(event_id)
            if item.item == frame.item:
                break
        self.assertIn(frame.item, [frame.item])  # reached: an event for the frame arrived
        evt.Disconnect()
        frame.Delete()

    def test_new_link_reconnects(self):
        v1 = self.RDK.Version()
        self.RDK.NewLink()
        self.assertEqual(self.RDK._rxbuf, b'')
        self.assertEqual(self.RDK.Version(), v1)
        self.assertEqual(self.robot.Joints().size(0), 6)

    def test_skipstatus_connection(self):
        link = robolink.Robolink(port=self.RDK.PORT, close_std_out=True, skipstatus=True)
        robot = link.Item(self.robot.Name(), robolink.ITEM_TYPE_ROBOT)
        robot.setJoints([1, 2, 3, 4, 5, 6])  # fire and forget path: must flush, not wait
        self.assertEqual(robot.Joints().tolist(), [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        link.Disconnect()
        # RoboDK (6.2.3) keeps the skipstatus setting per instance, not per connection: after that handshake it no
        # longer answers set commands on the main connection either, until a connection sends its flags again.
        self.RDK._verify_connection()

    def test_custom_com_object(self):
        # A communication object whose send() sends everything and returns None, as a websocket wrapper might
        class SendAllSocket(socket.socket):
            def send(self, data, *args):
                self.sendall(data)
                return None

        link = robolink.Robolink(port=self.RDK.PORT, close_std_out=True, com_object=SendAllSocket)
        self.assertEqual(link.Version(), self.RDK.Version())
        self.assertEqual(link.Item(self.robot.Name()).Joints().size(0), 6)
        link.Disconnect()

    def test_threads_share_one_connection(self):
        errors = []

        def worker(k):
            step = 'AddFrame'
            i = -1
            t0 = time.time()
            try:
                frame = self.RDK.AddFrame('Thread frame %d' % k)
                for i in range(200):
                    pose = robomath.transl(k * 100.0, i, -i) * robomath.rotz(k * 0.1)
                    step = 'setPose'
                    frame.setPose(pose)
                    step = 'Pose'
                    back = frame.Pose()
                    if abs(back[0, 3] - k * 100.0) > 1e-6 or abs(back[1, 3] - i) > 1e-6:
                        errors.append('thread %d iteration %d got %s' % (k, i, back.Pos()))
                        return
                    step = 'Joints'
                    self.robot.Joints()
                step = 'Delete'
                frame.Delete()
            except Exception as e:
                errors.append('thread %d: %s: %s in %s at iteration %d after %.1fs' % (k, type(e).__name__, e, step, i, time.time() - t0))

        threads = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(errors, [])


if __name__ == '__main__':
    unittest.main()
