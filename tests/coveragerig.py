"""V4T T4 test infrastructure: the real temporary store of `PinRig` plus the helpers to read the logical inventory the storage contracts
review, and to fabricate CONTROLLED SYNTHETIC receipts. A synthetic receipt is never evidence about the appliance and is never produced by
production code in T4 (no timing-aware archive writer exists before T5): it states what a verified receipt WOULD have to bind (the
export's own fingerprints and its dependency closure) so the coverage rule can be exercised on both sides of its boundary."""
from dataclasses import replace

from cue.domain import reconstruction as RC
from cue.domain import fingerprint as FP
from cue.storage import inventory as I
from cue.store import view as SV
from cue.store.timing_records import TimingSong
from tests.pinrig import PinRig


class CoverageRig(PinRig):
    # -- reading ------------------------------------------------------------------------------------------------------------
    def inventory(self) -> I.Inventory:
        inv = SV.inventory_from_snapshot(self.store.snapshot())
        assert inv is not None, 'the retention graph is not understood'
        return inv

    def entry(self, song='alpha') -> I.SongEntry:
        return self.inventory().song(song)

    def lib(self):
        return self.store.catalog.library

    def key(self, digest):
        return f'sha256:{digest}'

    def timing_keys(self, song='alpha') -> set:
        return {self.key(d) for d in self.store.catalog.timing.song(song).digests()}

    def audio_keys(self, song='alpha') -> set:
        return {d for d in self.entry(song).assets} - self.timing_keys(song)

    def pb(self, bid):
        return self.store.published_build(bid)

    # -- the export-side facts of a build (what a T5 writer would carry for it) ------------------------------------------------
    def build_timing(self, bid) -> RC.ExportTiming:
        """The timing an export of build `bid` carries: ONLY its own pinned approved revisions (never a working profile, a newer revision
        or another build's pins)."""
        pb = self.pb(bid)
        tc = self.store.catalog.timing
        songs = {p.song_id: TimingSong(revisions=(tc.song(p.song_id).revision(p.revision_id),)) for p in pb.pins}
        return RC.ExportTiming(songs, RC.pins_of(pb.pins), tuple(pb.stated))

    def full_timing(self, songs=('alpha',), pins=()) -> RC.ExportTiming:
        tc = self.store.catalog.timing
        return RC.ExportTiming({s: tc.song(s) for s in songs}, RC.pins_of(pins), ())

    # -- synthetic receipts ---------------------------------------------------------------------------------------------------
    def fps(self, song, profile, timing: RC.ExportTiming | None):
        play, full = FP.song_fingerprints(self.lib(), song, RC.song_components(profile, timing, song))
        return (play, full if profile == 'full' else None)

    def receipt(self, rid, song, profile, closure, fps, *, status='verified', revision=None) -> I.Receipt:
        e = self.entry(song)
        return I.Receipt(rid, {song: e.revision if revision is None else revision}, profile, status, frozenset(closure), 'USB', 1, None,
                         {song: fps})

    def coverage(self, receipts, song='alpha') -> dict:
        inv = replace(self.inventory(), receipts=tuple(receipts))
        return I.coverage(inv, inv.song(song))

    def revision_id(self, song='alpha') -> str:
        return self.lib().song(song).revisions[-1].revision_id

    def second_revision(self, song='alpha', n=1):
        """Approve another revision of the song's CURRENT song revision (a fresh candidate, so different profile bytes)."""
        return self.approved(song, n)
