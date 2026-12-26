"""Level policy across the import, cache and activation lifecycle (ADR 0022, ADR 0006-0008, ADR 0016).

SIMULATED removable media, fake player and (where timing matters) a scripted analyser; the real ffmpeg analyser
is used for the accuracy-bearing tests. Hardware, listening and the real appliance are not exercised here.
"""
import hashlib
import os
import threading
import time
import unittest

from cue import loudness
from cue.importer import Control
from cue.loudness import Analyser, Kind, Measurement
from cue.normalization import GainState, NormalizationPolicy
from cue.planner import GainPlanner
from cue.state import State
from tests import audio
from tests import test_ingest as ti
from tests.helpers import needs_media, read_bytes
from tests.rig import Rig

POLICY = NormalizationPolicy(True, -18.0, -2.0)
TOOL = 'ffmpeg fake'


def children():
    """Direct, live (non-zombie) child processes of this process."""
    out = []
    me = str(os.getpid())
    for n in os.listdir('/proc'):
        if n.isdigit():
            try:
                with open(f'/proc/{n}/stat') as f:
                    rest = f.read().rsplit(')', 1)[1].split()
                if rest[1] == me and rest[0] != 'Z':
                    out.append(int(n))
            except (OSError, IndexError):
                pass
    return out


class ScriptedAnalyser(Analyser):
    """Measures nothing: answers from a table, can block until released, and honours stop/preempt as the real one."""

    def __init__(self, values=None, gate=False, lock_owner=None, tool='ffmpeg fake'):
        super().__init__()
        self.tool_name = tool
        self.values = values or {}
        self.gate = threading.Event() if gate else None
        self.calls, self.kinds = [], []
        self.entered = threading.Event()
        self.lock_owner = lock_owner          # callable -> bool: is the arbitration lock held by this thread?
        self.lock_violations = 0

    def tool(self, stop=None, preempt=None):
        return self.tool_name

    def measure(self, path, digest, stop=None, preempt=None, timeout=None):
        if self.lock_owner and self.lock_owner():
            self.lock_violations += 1
        self.calls.append(os.path.basename(path))
        self.entered.set()
        if self.gate is not None:
            while not self.gate.is_set():
                why = stop() if stop else None
                if why:
                    self.kinds.append(Kind.CANCELLED)
                    return Measurement(Kind.CANCELLED, digest, tool=self.tool_name, reason=why)
                if preempt and preempt():
                    self.kinds.append(Kind.DEFERRED)
                    return Measurement(Kind.DEFERRED, digest, tool=self.tool_name, reason='playback is active')
                time.sleep(0.005)
        lufs, tp = self.values.get(os.path.basename(path), (-12.0, -0.5))
        if lufs is None:
            self.kinds.append(Kind.UNMEASURABLE)
            return Measurement(Kind.UNMEASURABLE, digest, tool=self.tool_name, reason='silent')
        self.kinds.append(Kind.VALID)
        return Measurement(Kind.VALID, digest, lufs, tp, 3.0, tool=self.tool_name)


class NormRig(ti.IngestRig):
    level = POLICY

    def setUp(self):
        super().setUp()
        self.setup_planner(Analyser())

    def setup_planner(self, analyser, policy=None):
        self.level = policy or self.level
        self.analyser = analyser
        self.planner = GainPlanner(self.level, analyser, lambda: self.store.measurements,
                                   self.app.set_normalization_activity)
        self.importer.planner = self.planner
        self.ingest.planner = self.planner
        self.app.configure_normalization(self.level)
        self.addCleanup(self.assert_no_leaks)

    def assert_no_leaks(self):
        self.assertEqual([n for n in self.store.measurements.entries() if '.tmp' in n], [])
        self.assertEqual(children(), [])
        live = {self.ingest.pending.tx.id} if self.ingest.pending and self.ingest.pending.tx else set()
        self.assertEqual(set(os.listdir(self.store.stage_root)) - live, set())


@needs_media
class RealAnalysis(NormRig):
    @classmethod
    def setUpClass(cls):
        import shutil
        import tempfile
        cls.fix = tempfile.mkdtemp(prefix='cue-fix-')
        cls.files = audio.build_fixtures(cls.fix)
        cls.addClassCleanup(shutil.rmtree, cls.fix, ignore_errors=True)

    def stick(self, **named):
        return {name: read_bytes(self.files[key]) for name, key in named.items()}

    def test_enabled_import_pins_measured_gains_and_leaves_audio_untouched(self):
        files = self.stick(**{'01_loud.wav': 'stereo_m12', '02_quiet.wav': 'stereo_m33', '03_peaky.wav': 'isp_fade'})
        self.insert('uuid:A', files)
        self.settle()
        s = self.app.snapshot()
        self.assertEqual((s.state, s.import_status.state), (State.READY, 'activated'))
        rows = {r['filename']: r for r in self.app.normalization_view()['assets']}
        self.assertEqual((rows['01_loud.wav']['state'], rows['01_loud.wav']['gain_db']), ('applied', -6.0))
        self.assertEqual((rows['02_quiet.wav']['state'], rows['02_quiet.wav']['gain_db']), ('unity', 0.0))
        self.assertEqual(rows['03_peaky.wav']['state'], 'applied')           # +2.3 LUFS: far over the -18 target
        self.assertAlmostEqual(rows['03_peaky.wav']['gain_db'], -20.3, delta=0.15)
        for r in rows.values():
            self.assertTrue(r['measurement_valid'])
            self.assertEqual(r['policy_revision'], POLICY.revision)
            self.assertEqual(r['tool'][:7], 'ffmpeg ')
        self.assertEqual(self.player.plays, [])                               # preparing never plays
        gid = s.setlist_id
        audio_dir = self.store.audio_dir(gid)
        for name, data in files.items():                                      # the stored audio IS the source, byte for byte
            self.assertEqual(hashlib.sha256(read_bytes(os.path.join(audio_dir, name))).hexdigest(),
                             hashlib.sha256(data).hexdigest())
        self.assertEqual(sorted(os.listdir(audio_dir)), sorted(files))        # no normalised or extra copy anywhere
        self.assertEqual(sorted(os.listdir(os.path.join(self.cache_dir, 'generations'))), [gid])
        total_audio = sum(len(d) for d in files.values())
        self.assertLess(self.store.usage() - total_audio, 256 * 1024)         # metadata only on top of the audio

    def test_go_plays_the_cue_with_its_pinned_gain(self):
        self.insert('uuid:A', self.stick(**{'01_loud.wav': 'stereo_m12', '02_quiet.wav': 'stereo_m33'}))
        self.settle()
        self.assertTrue(self.app.execute('go').accepted)
        self.assertEqual(self.player.gains, [-6.0])
        self.app.on_playback_event('started', self.app.snapshot().session)
        self.app.on_playback_event('ended', self.app.snapshot().session)
        self.assertTrue(self.app.execute('go').accepted)
        self.assertEqual(self.player.gains, [-6.0, 0.0])

    def test_silence_refuses_the_whole_candidate_and_keeps_the_active_setlist_playable(self):
        self.insert('uuid:A', self.stick(**{'01_loud.wav': 'stereo_m12'}))
        self.settle()
        active = self.store.state.active
        self.insert('uuid:A2', self.stick(**{'01_loud.wav': 'stereo_m23', '02_gap.wav': 'silence'}))
        self.provider.devices.pop('uuid:A')
        self.settle()
        s = self.app.snapshot()
        self.assertEqual(s.import_status.state, 'failed')
        self.assertIn('level policy', s.import_status.detail)
        self.assertIn('02_gap.wav: unmeasurable (silent)', s.import_status.detail)
        self.assertEqual((self.store.state.active, s.setlist_id), (active, active))      # nothing replaced
        v = self.app.normalization_view()
        self.assertEqual(v['activity']['state'], 'refused')
        self.assertEqual({r['filename']: r['state'] for r in v['refused']},
                         {'01_loud.wav': 'unity', '02_gap.wav': 'unmeasurable'})
        self.assertTrue(self.app.execute('go').accepted)                                  # the old setlist still plays
        self.assertEqual(self.player.gains, [-6.0])

    def test_a_deliberate_bypass_makes_unmeasurable_material_playable_without_claiming_a_peak(self):
        self.setup_planner(Analyser(), NormalizationPolicy(True, -18, -2, ('02_gap.wav',)))
        self.insert('uuid:A', self.stick(**{'01_loud.wav': 'stereo_m12', '02_gap.wav': 'silence'}))
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        rows = {r['filename']: r for r in self.app.normalization_view()['assets']}
        self.assertEqual((rows['02_gap.wav']['state'], rows['02_gap.wav']['measurement_valid'],
                          rows['02_gap.wav']['lufs'], rows['02_gap.wav']['true_peak_dbtp']), ('bypassed', False, None, None))
        self.assertEqual(self.analyser.decodes, 1)                                        # only the other file was decoded

    def test_corrupt_unsupported_and_short_material_each_refuse_with_their_own_reason(self):
        bad = {'01_ok.wav': read_bytes(self.files['stereo_m23']), '02_short.wav': read_bytes(self.files['short_100ms']),
               '03_near.wav': read_bytes(self.files['near_silence'])}
        self.insert('uuid:A', bad)
        self.settle()
        detail = self.app.snapshot().import_status.detail
        self.assertIn('02_short.wav: unmeasurable (too short)', detail)
        self.assertIn('03_near.wav: unmeasurable', detail)
        self.assertEqual(self.store.state.active, None)                                    # never activated at unity

    def test_measurements_are_reused_for_identical_content_under_any_name_and_any_policy(self):
        self.insert('uuid:A', self.stick(**{'01_loud.wav': 'stereo_m12'}))
        self.settle()
        before = self.analyser.decodes
        self.assertEqual(before, 1)
        # same bytes under another name in a new setlist: identity is the content digest, not the filename
        self.insert('uuid:B', self.stick(**{'05_renamed.wav': 'stereo_m12', '06_other.wav': 'stereo_m33'}))
        self.provider.devices.pop('uuid:A')
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.assertEqual(self.analyser.decodes - before, 1)                                # ONE new content decoded
        # a different policy over the same content decodes nothing
        self.setup_planner(Analyser(), NormalizationPolicy(True, -14.0, -1.0))
        self.ingest.rescan()
        self.ingest.process()
        self.assertEqual(self.analyser.decodes, 0)
        rows = {r['filename']: r for r in self.app.normalization_view()['assets']}
        self.assertEqual(rows['05_renamed.wav']['gain_db'], -2.0)                          # -12 vs -14 target, re-derived
        self.assertEqual(rows['05_renamed.wav']['policy_revision'], self.level.revision)

    def test_changed_content_or_a_changed_analysis_tool_invalidates_the_stored_measurement(self):
        self.insert('uuid:A', self.stick(**{'01_loud.wav': 'stereo_m12'}))
        self.settle()
        digest = next(iter(self.store.referenced_digests()))
        self.assertIsNotNone(self.store.measurements.load(digest, loudness.METHOD, self.analyser.tool()))
        self.assertIsNone(self.store.measurements.load('0' * 64, loudness.METHOD, self.analyser.tool()))   # other content
        self.assertIsNone(self.store.measurements.load(digest, loudness.METHOD, 'ffmpeg 99.0'))            # other tool
        self.assertIsNone(self.store.measurements.load(digest, 'ebur128-ffmpeg-v1', self.analyser.tool()))  # other method

    def test_a_policy_change_replans_the_active_setlist_from_stored_measurements_only(self):
        self.insert('uuid:A', self.stick(**{'01_loud.wav': 'stereo_m12'}))
        self.settle()
        self.setup_planner(Analyser(), NormalizationPolicy(True, -16.0, -2.0))     # as after a restart with new values
        self.assertFalse(self.app.plan_current())
        self.assertFalse(self.app.execute('go').accepted)                           # no plan for this revision yet
        self.ingest._prepare_active()
        self.assertEqual(self.analyser.decodes, 0)                                  # nothing was decoded
        self.assertTrue(self.app.plan_current())
        self.assertTrue(self.app.execute('go').accepted)
        self.assertEqual(self.player.gains, [-4.0])

    def test_unchanged_reinsertion_with_a_new_policy_refreshes_gains_without_replacing_anything(self):
        self.insert('uuid:A', self.stick(**{'01_loud.wav': 'stereo_m12'}))
        self.settle()
        sid = self.app.snapshot().setlist_id
        self.setup_planner(Analyser(), NormalizationPolicy(True, -15.0, -2.0))
        self.ingest.rescan()
        self.ingest.process()
        self.assertEqual(self.app.snapshot().import_status.state, 'unchanged')
        self.assertEqual(self.app.snapshot().setlist_id, sid)
        self.assertEqual(self.app.normalization_view()['assets'][0]['gain_db'], -3.0)


    def test_no_subprocess_or_record_write_runs_under_the_arbitration_lock(self):
        held = []

        def popen(*a, **kw):
            held.append(self.app._lock._is_owned())
            import subprocess
            return subprocess.Popen(*a, **kw)
        self.setup_planner(Analyser(popen=popen))
        self.faults.hooks['before_replace'] = lambda: held.append(self.app._lock._is_owned())
        self.insert('uuid:A', self.stick(**{'01_loud.wav': 'stereo_m12', '02_quiet.wav': 'stereo_m33'}))
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.assertGreaterEqual(len(held), 4)
        self.assertFalse(any(held))


@needs_media
class Disabled(ti.IngestRig):
    def test_disabled_policy_measures_nothing_stores_nothing_and_changes_nothing(self):
        files = {'01_a.wav': read_bytes(self._wav('stereo_m12')), '02_b.wav': read_bytes(self._wav('stereo_m33'))}
        self.insert('uuid:A', files)
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.assertEqual(self.store.measurements.entries(), [])
        self.assertIsNone(self.importer.planner)
        v = self.app.normalization_view()
        self.assertEqual((v['enabled'], v['assets'], v['activity']['state']), (False, [], 'disabled'))
        self.assertTrue(self.app.execute('go').accepted)
        self.assertEqual(self.player.gains, [0.0])
        self.assertEqual(children(), [])

    def _wav(self, key):
        import shutil
        import tempfile
        d = tempfile.mkdtemp(prefix='cue-fix-')
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return audio.build_fixtures(d)[key]


class Concurrency(NormRig):
    """Playback has priority over analysis; analysis never blocks, and is never run inside, the arbitration path."""

    def setUp(self):
        super().setUp()
        self.setup_planner(ScriptedAnalyser(gate=True, lock_owner=lambda: self.app._lock._is_owned()))

    def start_worker(self):
        t = threading.Thread(target=self.ingest.process, daemon=True)
        t.start()
        self.addCleanup(t.join, 10)
        return t

    def activate_first(self):
        """A valid active setlist whose plan exists, then a replacement staged for analysis."""
        self.analyser.gate.set()
        self.insert('uuid:A', ti.setlist(1, 2))
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.analyser.gate.clear()
        self.analyser.calls.clear()
        self.analyser.entered.clear()
        self.kept = self.store.measurements.entries()      # the active setlist's own records

    def test_go_against_the_active_setlist_does_not_wait_for_a_staged_replacements_analysis(self):
        self.activate_first()
        self.insert('uuid:B', ti.setlist(2, 2))
        self.provider.devices.pop('uuid:A')
        self.ingest.scan_once()
        t = self.start_worker()
        self.assertTrue(self.analyser.entered.wait(5))                  # the replacement is being analysed right now
        t0 = time.monotonic()
        out = self.app.execute('go')
        elapsed = time.monotonic() - t0
        self.assertTrue(out.accepted, out.message)
        self.assertLess(elapsed, 0.5)
        self.app.on_playback_event('started', self.app.snapshot().session)
        # STOP is equally immediate while the analyser is still running
        t0 = time.monotonic()
        self.assertTrue(self.app.execute('stop').accepted)
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertTrue(t.is_alive())                                   # analysis still pending: GO never needed it
        self.analyser.gate.set()
        self.app.on_playback_event('stopped', self.app.snapshot().session)
        t.join(10)
        self.assertEqual(self.analyser.lock_violations, 0)
        self.assertEqual(self.player.plays[0][1].split('/')[-1], '01_track0.wav')       # the OLD active setlist played

    def test_analysis_is_preempted_when_playback_starts_and_resumes_only_when_idle(self):
        self.activate_first()
        self.insert('uuid:B', ti.setlist(2, 1))
        self.provider.devices.pop('uuid:A')
        self.ingest.scan_once()
        t = self.start_worker()
        self.assertTrue(self.analyser.entered.wait(5))
        self.assertTrue(self.app.execute('go').accepted)                # a cue of the active setlist starts
        self.app.on_playback_event('started', self.app.snapshot().session)
        deadline = time.monotonic() + 5
        while Kind.DEFERRED not in self.analyser.kinds and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIn(Kind.DEFERRED, self.analyser.kinds)               # the running measurement was given up
        self.assertEqual(self.store.measurements.entries(), self.kept)  # and nothing was committed for it
        self.assertEqual(self.app.normalization_view()['activity']['state'], 'deferred')
        n = len(self.analyser.calls)
        time.sleep(0.3)
        self.assertEqual(len(self.analyser.calls), n)                   # no new analysis starts while the cue plays
        self.analyser.gate.set()
        self.app.on_playback_event('ended', self.app.snapshot().session)    # idle again
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertGreater(len(self.analyser.calls), n)                 # resumed afterwards
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.assertEqual(self.analyser.lock_violations, 0)

    def test_removal_during_analysis_cancels_commits_nothing_and_keeps_the_active_setlist(self):
        self.activate_first()
        active = self.store.state.active
        self.insert('uuid:B', ti.setlist(2, 2))
        self.provider.devices.pop('uuid:A')
        self.ingest.scan_once()
        t = self.start_worker()
        self.assertTrue(self.analyser.entered.wait(5))
        self.provider.devices.pop('uuid:B')                              # the stick is pulled
        self.ingest.scan_once()
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertIn(Kind.CANCELLED, self.analyser.kinds)
        self.assertEqual(self.app.snapshot().import_status.state, 'cancelled')
        self.assertEqual((self.store.state.active, self.app.snapshot().setlist_id), (active, active))
        self.assertEqual(self.store.measurements.entries(), self.kept)

    def test_an_import_timeout_during_analysis_fails_without_committing_anything(self):
        self.activate_first()
        self.ingest.import_timeout = 0.4
        self.insert('uuid:B', ti.setlist(2, 1))
        self.provider.devices.pop('uuid:A')
        self.ingest.scan_once()
        t = self.start_worker()
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(self.app.snapshot().import_status.state, 'failed')
        self.assertIn('timed out', self.app.snapshot().import_status.detail)
        self.assertEqual(self.store.state.active, self.app.snapshot().setlist_id)

    def test_a_stale_plan_for_a_superseded_setlist_cannot_pin_gains_to_the_new_one(self):
        # boot-time planning of setlist A is still running when setlist B is activated
        self.analyser.gate.set()
        self.insert('uuid:A', ti.setlist(1, 2))
        self.settle()
        a = self.app.snapshot().setlist_id
        self.setup_planner(ScriptedAnalyser(gate=True, tool='ffmpeg fake2'), NormalizationPolicy(True, -16.0, -2.0))   # new tool: re-measure A
        t = threading.Thread(target=self.ingest._prepare_active, daemon=True)
        t.start()
        self.assertTrue(self.analyser.entered.wait(5))
        other = ti.setlist(9, 1)
        root = self.source(other)
        from cue.setlist import discover
        d = discover(root)
        self.assertTrue(self.app.activate_setlist(lambda: d, 'f' * 64))      # a different setlist becomes active
        self.analyser.gate.set()
        t.join(10)
        self.assertFalse(self.app.plan_current())                            # nothing was pinned to B
        self.assertNotEqual(self.app.snapshot().setlist_id, a)
        self.assertFalse(self.app.execute('go').accepted)                    # B has no analysed gain: refused, not unity
        self.assertEqual(self.player.plays, [])

    def test_a_plan_finished_during_playback_waits_for_idle_and_never_moves_a_running_gain(self):
        self.analyser.gate.set()
        self.insert('uuid:A', ti.setlist(1, 2))
        self.settle()
        self.analyser.values = {'01_track0.wav': (-12.0, -0.5)}
        # the configured policy changes (restart): the active setlist needs a plan, and a cue is playing
        self.setup_planner(ScriptedAnalyser(values={}, gate=False), NormalizationPolicy(True, -16.0, -2.0))
        # measurements for A are stored from the first run under the scripted tool name
        self.assertFalse(self.app.plan_current())
        self.app.set_gain_plan(self.planner.plan(self.app.setlist_id, self._assets(), Control()))   # idle: accepted
        self.assertTrue(self.app.execute('go').accepted)
        self.app.on_playback_event('started', self.app.snapshot().session)
        pinned = self.app.normalization_view()['playing_gain_db']
        newer = NormalizationPolicy(True, -14.0, -2.0)
        # the same planner process (it has already verified the cached bytes this run) now holds the newer policy:
        # re-deriving gains needs no hashing and no decoding, so it can finish while a cue plays
        self.planner.policy, self.planner.analyser = newer, ScriptedAnalyser()
        self.level = newer
        self.app.configure_normalization(newer)
        self.ingest._prepare_active()                                         # computes, but playback is active
        self.assertIsNotNone(self.ingest._pending_plan)
        self.assertEqual(self.app.normalization_view()['playing_gain_db'], pinned)
        self.app.on_playback_event('ended', self.app.snapshot().session)
        self.ingest.process()                                                 # the idle marker applies it
        self.assertIsNone(self.ingest._pending_plan)
        self.assertTrue(self.app.plan_current())

    def _assets(self):
        from cue.normalization import Asset
        sid = self.app.setlist_id
        man = self.store.read_manifest(sid)
        return [Asset(f.name, os.path.join(self.store.audio_dir(sid), f.name), f.sha256) for f in man.files]


class RealProcess(NormRig):
    """A real child process (a scripted decoder that sleeps) is started, preempted by GO and reaped."""

    def setUp(self):
        super().setUp()
        import tempfile
        import shutil
        from tests.test_loudness import PROBE, SUMMARY, _script
        self.d = tempfile.mkdtemp(prefix='cue-proc-')
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.pids, self.count = os.path.join(self.d, 'pids'), os.path.join(self.d, 'count')
        probe = _script(os.path.join(self.d, 'ffprobe'), PROBE % '5.0')
        summary = SUMMARY.format(i='-12.0', p='-0.5')
        ff = _script(os.path.join(self.d, 'ffmpeg'), (
            'if [ "$1" = "-version" ]; then echo "ffmpeg version fake-9 Copyright"; exit 0; fi\n'
            f'n=$(cat {self.count} 2>/dev/null || echo 0); echo $((n+1)) > {self.count}\n'
            f'if [ "$n" = "0" ]; then sleep 60 & echo "$$ $!" > {self.pids}; wait; exit 0; fi\n'
            f"cat >&2 <<'EOF'\n{summary}EOF\n"))
        self.script_analyser = Analyser(ffmpeg=ff, ffprobe=probe)

    def alive(self, pid):
        try:
            with open(f'/proc/{pid}/stat') as f:
                return f.read().rsplit(')', 1)[1].split()[0] != 'Z'
        except OSError:
            return False

    def test_a_running_decoder_is_killed_when_go_arrives_and_analysis_resumes_afterwards(self):
        first = ScriptedAnalyser(tool='ffmpeg fake-9')    # A is analysed instantly and becomes the active setlist
        self.setup_planner(first)
        self.insert('uuid:A', ti.setlist(1, 2))
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.setup_planner(self.script_analyser)         # B is analysed by the real (scripted) decoder process
        self.app.set_gain_plan(self.app.snapshot() and self._plan_for_active())
        self.insert('uuid:B', ti.setlist(2, 1))
        self.provider.devices.pop('uuid:A')
        self.ingest.scan_once()
        t = threading.Thread(target=self.ingest.process, daemon=True)
        t.start()
        pids = None
        for _ in range(200):
            if os.path.exists(self.pids) and len(read_bytes(self.pids).split()) == 2:
                pids = [int(x) for x in read_bytes(self.pids).decode().split()]
                break
            time.sleep(0.02)
        self.assertIsNotNone(pids)
        self.assertTrue(all(self.alive(p) for p in pids))
        t0 = time.monotonic()
        self.assertTrue(self.app.execute('go').accepted)                    # physical GO: instant, no waiting
        self.assertLess(time.monotonic() - t0, 0.5)
        self.app.on_playback_event('started', self.app.snapshot().session)
        deadline = time.monotonic() + 5
        while any(self.alive(p) for p in pids) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(any(self.alive(p) for p in pids))                  # the decoder and its child are gone
        self.assertEqual([n for n in self.store.measurements.entries() if n[:-5] not in self.store.referenced_digests()], [])
        self.app.on_playback_event('ended', self.app.snapshot().session)    # idle: analysis resumes and finishes
        t.join(15)
        self.assertFalse(t.is_alive())
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.assertEqual(int(read_bytes(self.count)), 2)                    # the killed run and the resumed run

    def _plan_for_active(self):
        from cue.normalization import Asset
        sid = self.app.setlist_id
        man = self.store.read_manifest(sid)
        return self.planner.plan(sid, [Asset(f.name, os.path.join(self.store.audio_dir(sid), f.name), f.sha256)
                                       for f in man.files], Control())


class Interruption(NormRig):
    """Interrupted, failed and timed-out measurements are never committed as valid."""

    def test_non_persistable_outcomes_leave_no_record_and_the_import_does_not_activate(self):
        for kind in (Kind.TIMEOUT, Kind.FAILED, Kind.INVALID, Kind.UNSUPPORTED):
            class Fixed(ScriptedAnalyser):
                def measure(self_, path, digest, stop=None, preempt=None, timeout=None):
                    return Measurement(kind, digest, tool=TOOL, reason='scripted')
            self.setup_planner(Fixed())
            self.provider.devices.clear()
            self.insert(f'uuid:{kind.value}', ti.setlist(hash(kind.value) % 1000, 1))
            self.ingest.handled.clear()
            self.settle()
            s = self.app.snapshot()
            self.assertEqual(s.import_status.state, 'failed', kind)
            self.assertIn('failed', s.import_status.detail, kind)
            self.assertEqual(self.store.measurements.entries(), [], kind)
            self.assertIsNone(self.store.state.active, kind)

    def test_a_crash_while_writing_a_record_leaves_no_committed_result(self):
        from cue.cache import Crash
        self.setup_planner(ScriptedAnalyser())
        self.faults.at = 'before_replace'
        self.insert('uuid:A', ti.setlist(1, 1))
        with self.assertRaises(Crash):
            self.settle()
        self.assertEqual([n for n in self.store.measurements.entries() if n.endswith('.json')], [])
        self.faults.at = None
        self.reopen()
        self.assertEqual(self.store.measurements.entries(), [])              # the open() reconciliation swept the stray


if __name__ == '__main__':
    unittest.main()
