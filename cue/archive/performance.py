"""The export representation of ONE immutable published build (V4T T3): the single construction of an `ExportSource` from a published
build, shared by the backup service (which writes it) and by publication admission (which measures the PROJECTED build before it exists),
so the writer and the admission can never disagree about what a performance export contains.

A performance export of a build is derived from that build and nothing else (V4.3 F03): the revisions it pinned, the setlist as it was
published, its asset closure, its approved pinned gains and policy, and its capability metadata. The mutable setlist and the latest
editable revisions are never consulted for what the build pinned. A `full` export additionally carries every revision and the draft
of those songs. Timing dependencies are added by the caller (`timing`: {song_id: TimingSong} holding ONLY the pinned approved revisions,
never an observation, a candidate or a working association); their two documents are ordinary content-addressed assets of the song that
pins them, exactly as the format 2 `timing` block (`archive.timing_block`) names them. Pure: no I/O."""
from ..domain import capabilities as CAP
from ..domain.model import Library
from ..store import schema as SS
from . import schema as A
from ..domain import reconstruction as RC
from . import writer as W

GAIN_FIELDS = SS._GAIN_KEYS


class SourceError(Exception):
    """The published build cannot be represented as this export (a stable message; the caller maps it to its own refusal)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def source_from_build(lib: Library, pb, profile: str, *, sizes=None, objects=None, opener=None, version: str = '1',
                      timing: dict | None = None, scope=None) -> W.ExportSource:
    """`lib` is the retained library, `pb` the (published or projected) build, `sizes` an explicit {digest: size} or None to take every size
    from `objects` ({digest: record with .size}). `timing` = {song_id: TimingSong} of the pinned revisions only."""
    snapshot = pb.snapshot
    if snapshot is None or len(snapshot.setlists) != 1:
        raise SourceError('the published build cannot be exported faithfully')
    sl = snapshot.setlists[0]
    pinned = {e.song_id: e.revision for e in pb.build.entries}
    songs = []
    for sid in dict.fromkeys(sl.songs):
        if profile == 'full':
            try:
                songs.append(lib.song(sid))
            except KeyError:
                raise SourceError('a song of the published build is no longer retained') from None
        else:
            songs.append(snapshot.song(sid))
    need = {l.asset_id for s in songs for r in s.revisions for c in r.cues for l in c.layers}
    need |= {l.asset_id for s in songs if s.draft for c in s.draft.cues for l in c.layers}
    by_id = {a.asset_id: a for a in lib.assets}
    by_id.update({a.asset_id: a for a in snapshot.assets})
    sub = Library(tuple(by_id[a] for a in sorted(need)), tuple(songs), (sl,))
    out = []
    for s in songs:
        now = lib.song(s.song_id) if profile == 'performance' else s
        rid = pinned[s.song_id].revision_id
        idx = next((n for n, r in enumerate(now.revisions, 1) if r.revision_id == rid), None)
        if idx is None:
            raise SourceError('a pinned revision is no longer retained')
        docs = set(timing[s.song_id].digests()) if timing and s.song_id in timing else set()
        out.append(A.SongOut(s.song_id, s.label or s.song_id, s.revisions[-1].revision_id,
                             idx if profile == 'performance' else len(s.revisions),
                             tuple(sorted(set(A.song_closure(sub, s.song_id, profile)) | docs))))
    closure = {d for so in out for d in so.assets}
    if sizes is None:
        sizes = {d: objects[d].size for d in closure if d in objects}
    gains = {aid: {k: getattr(g, k) for k in GAIN_FIELDS} for aid, g in pb.gains.items()}
    info = A.BuildInfo(pb.build_id, pb.setlist_id, pb.library_generation,
                       {'enabled': pb.policy.enabled, 'revision': pb.policy.revision, 'target_lufs': pb.policy.target_lufs,
                        'true_peak_ceiling_dbtp': pb.policy.true_peak_ceiling_dbtp},
                       tuple((e.song_id, e.revision.revision_id) for e in pb.build.entries),
                       tuple(sorted(pb.required)), tuple(sorted(pb.stated)), dict(pb.reserved or {}))
    # F13: the archive's RECONSTRUCTION requirements (what restoring everything it carries needs: what its content derives plus what the build requires)
    # are a different scope from the build's own immutable requirements. `archive.writer.format_of` decides whether one list can serve both scopes; it never
    # names a capability. (`legacy_cue` is the marker of "nothing beyond a legacy cue", not a capability of its own.)
    required = tuple(sorted(set(A.required_capabilities(sub)) | set(pb.required)))
    stated = tuple(sorted(pb.stated))
    # the export binds the timing of ITS build: the build's own pins and the records `timing` supplies, never a working profile, a newer
    # approved revision or the pins of another retained build (T4). A build that pins timing always carries an ExportTiming, so a caller
    # that supplied no records is detected by the identity as inconsistent rather than silently timing-independent.
    export_timing = RC.ExportTiming(dict(timing or {}), RC.pins_of(pb.pins), tuple(pb.stated), scope) if (timing or pb.pins or scope) else None
    return W.ExportSource(profile, 'setlist', pb.setlist_id, sub, tuple(out), sizes, opener, gains, {}, dict(pb.reserved or {}), required,
                          version, info, stated, export_timing)
