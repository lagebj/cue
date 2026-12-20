"""The display link framing, its golden vectors (shared with the Android parser tests) and the replay tool."""
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

from cue.display import protocol as P
from tests.displayrig import FIXTURES, ROOT, status

VECTORS = os.path.join(ROOT, 'tests', 'fixtures', 'display', 'frames.json')
ENV = dict(os.environ, PYTHONPATH=ROOT)


def raw_frame(version=1, ftype=1, length=None, payload=b'x', crc=None, magic=b'CD'):
    head = struct.pack('>2sBBI', magic, version, ftype, len(payload) if length is None else length)
    c = zlib.crc32(head[2:] + payload) if crc is None else crc
    return head + payload + struct.pack('>I', c)


def run(chunks):
    p = P.FrameParser()
    out = []
    for c in chunks:
        out += p.feed(c)
    return out


def vectors() -> dict:
    ready = status('state_ready', seq=7)
    f1, f2 = P.encode(P.T_STATUS, ready), P.notice('stale', 'no fresh heartbeat from Cue')
    big = P.encode(P.T_STATUS, b'{' + b' ' * (P.MAX_PAYLOAD - 2) + b'}')
    cases = {
        'one frame': [f1],
        'one byte at a time': [f1[i:i + 1] for i in range(len(f1))],
        'two frames in one read': [f1 + f2],
        'frame split across three reads': [f1[:3], f1[3:900], f1[900:]],
        'split inside the header': [f1[:5], f1[5:]],
        'garbage before a frame': [b'\x00\xffgarbage', f1],
        'damaged crc then a good frame': [bytearray(f1[:-1] + bytes([f1[-1] ^ 1])) and bytes(f1[:-1] + bytes([f1[-1] ^ 1])) + f2],
        'other link version': [raw_frame(version=2), f2],
        'length zero': [raw_frame(length=0, payload=b'') , f2],
        'length beyond the cap': [raw_frame(length=P.MAX_PAYLOAD + 1), f2],
        'unknown type is skipped': [raw_frame(ftype=9, payload=b'abc'), f2],
        'maximum payload': [big],
        'truncated then silence': [f1[:100]],
        'magic split across reads': [b'zz' + f2[:1], f2[1:]],
    }
    return {name: {'chunks': [bytes(c).hex() for c in chunks],
                   'events': [[e[0], *(x.hex() if isinstance(x, bytes) else x for x in e[1:])] for e in run(chunks)]}
            for name, chunks in cases.items()}


class Framing(unittest.TestCase):
    def test_frame_layout_is_the_documented_one(self):
        f = P.encode(P.T_STATUS, b'abc')
        self.assertEqual(f[:8], b'CD\x01\x01\x00\x00\x00\x03')
        self.assertEqual(f[8:11], b'abc')
        self.assertEqual(struct.unpack('>I', f[11:])[0], zlib.crc32(f[2:11]))

    def test_oversize_and_empty_payloads_are_refused_at_encoding(self):
        with self.assertRaises(ValueError):
            P.encode(P.T_STATUS, b'x' * (P.MAX_PAYLOAD + 1))
        with self.assertRaises(ValueError):
            P.encode(P.T_STATUS, b'')
        with self.assertRaises(ValueError):
            P.encode(7, b'x')
        self.assertEqual(P.MAX_PAYLOAD, 32768)

    def test_every_split_of_two_frames_yields_the_same_frames(self):
        a, b = P.encode(P.T_STATUS, status(seq=3)), P.notice('waiting', 'no status from Cue yet')
        stream = a + b
        want = [('frame', 1, status(seq=3)), ('frame', 2, json.dumps({'link': 'waiting', 'detail': 'no status from Cue yet'}, separators=(',', ':')).encode())]
        for cut in range(1, len(stream)):
            self.assertEqual(run([stream[:cut], stream[cut:]]), want, cut)

    def test_buffer_stays_bounded_under_a_garbage_flood(self):
        p = P.FrameParser()
        for _ in range(200):
            p.feed(b'\xaa' * 4096)
            self.assertLessEqual(len(p._buf), P.MAX_FRAME)
        p.feed(b'CD\x01\x01\x00\x00\x80\x00' + b'z' * 100)
        self.assertLessEqual(len(p._buf), P.MAX_FRAME)

    def test_a_damaged_frame_costs_only_that_frame(self):
        good = P.encode(P.T_STATUS, status(seq=1))
        bad = bytearray(P.encode(P.T_STATUS, status(seq=2)))
        bad[20] ^= 0xFF
        events = run([bytes(bad) + good])
        self.assertEqual([e for e in events if e[0] == 'frame'], [('frame', 1, status(seq=1))])
        self.assertIn(('error', 'crc'), events)

    def test_notice_text_is_capped_and_links_are_validated(self):
        n = P.notice('invalid', 'x' * 1000)
        self.assertLess(len(n), 300)
        with self.assertRaises(ValueError):
            P.notice('live', 'no')

    def test_golden_vectors_match_the_implementation(self):
        v = vectors()
        if os.environ.get('CUE_UPDATE_FIXTURES'):
            with open(VECTORS, 'w') as f:
                json.dump(v, f, indent=1, sort_keys=True)
                f.write('\n')
        with open(VECTORS) as f:
            self.assertEqual(json.load(f), v, 'regenerate deliberately: CUE_UPDATE_FIXTURES=1 python3 -m unittest tests.test_display_protocol')


class Replay(unittest.TestCase):
    def run_replay(self, *args, timeout=20):
        return subprocess.run([sys.executable, '-m', 'cue.display.replay', *args], env=ENV, capture_output=True, text=True, timeout=timeout)

    def test_refuses_the_production_directory(self):
        r = self.run_replay('--out', '/run/cue/status.json', 'state_ready')
        self.assertEqual(r.returncode, 2)
        self.assertIn('refusing', r.stderr)

    def test_unknown_fixture_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_replay('--out', os.path.join(d, 's.json'), 'nope').returncode, 2)

    def test_writes_valid_advancing_messages_with_a_stable_instance_and_a_new_one_on_request(self):
        from cue import presentation as pr
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 's.json')
            proc = subprocess.Popen([sys.executable, '-m', 'cue.display.replay', '--out', out, '--hold', '0.6', '--rate', '20',
                                     'state_ready', '@newinstance', 'state_playing'], env=ENV)
            seen = []
            import time
            end = time.monotonic() + 10
            while proc.poll() is None and time.monotonic() < end:
                try:
                    with open(out, 'rb') as f:
                        msg, _, _ = pr.decode(f.read())
                except FileNotFoundError:
                    msg = None
                if msg and (not seen or seen[-1] != (msg['app']['instance'], msg['seq'])):
                    seen.append((msg['app']['instance'], msg['seq'], msg['playback']['state']))
                time.sleep(0.01)
            proc.wait(5)
            self.assertGreater(len(seen), 5)
            instances = list(dict.fromkeys(s[0] for s in seen))
            self.assertEqual(len(instances), 2)
            for inst in instances:
                seqs = [s[1] for s in seen if s[0] == inst]
                self.assertEqual(seqs, sorted(seqs))
            self.assertEqual({s[2] for s in seen}, {'ready', 'playing'})
            self.assertEqual([f for f in os.listdir(d) if f != 's.json'], [])


class Isolation(unittest.TestCase):
    def test_cue_core_never_imports_the_display_package(self):
        import ast
        for name in sorted(f for f in os.listdir(os.path.join(ROOT, 'cue')) if f.endswith('.py')):
            with open(os.path.join(ROOT, 'cue', name), encoding='utf-8') as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                mods = [node.module or ''] if isinstance(node, ast.ImportFrom) else \
                    [a.name for a in node.names] if isinstance(node, ast.Import) else []
                for m in mods:
                    self.assertFalse(m == 'display' or m.startswith('display.') or m.startswith('cue.display'), f'{name} imports {m}')
                if isinstance(node, ast.ImportFrom) and node.level == 1 and any(a.name == 'display' for a in node.names):
                    self.fail(f'{name} imports the display package')

    def test_the_adapter_imports_only_the_presentation_contract_from_cue(self):
        import ast
        for name in ('adapter.py', 'protocol.py', 'aoa.py', 'config.py', 'replay.py', '__main__.py'):
            with open(os.path.join(ROOT, 'cue', 'display', name), encoding='utf-8') as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level == 2:
                    self.assertIn(node.module, ('presentation', 'config', None, 'logs'), f'{name}: {node.module}')
                if isinstance(node, ast.ImportFrom) and node.level == 3:
                    self.fail(f'{name} reaches outside cue')

    def test_the_adapter_is_not_wired_into_the_core_unit_or_installer(self):
        for rel in ('deployment/systemd/cue.service', 'deployment/install.sh'):
            with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
                text = f.read()
            self.assertNotIn('cue-display', text, rel)
            self.assertNotIn('python3-usb', text, rel)


if __name__ == '__main__':
    unittest.main()
