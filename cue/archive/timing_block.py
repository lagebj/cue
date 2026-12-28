"""The canonical archive format 2 `timing` block (ADR 0043 section 5), as a PURE representation (V4T T2, decision D1).

T2 establishes WHAT the block is and measures it on the real serialiser, so backup viability is judged on the actual archive shape. It
writes no archive, reads none and restores nothing: the format 2 writer, reader, verification and restore are T5. T5 reuses this
module; it may add the pins a published build supplies (T3) but may not change the shape of what is here.

    {profiles:     [{song_id, revision_id, index, revision_digest, profile_digest, state, supersedes}],
     candidates:   [{song_id, candidate_id, digest, based_on, seq}],
     observations: [{song_id, digest, run_id, seq}],
     working:      {song_id: {candidate_id, cues: {passage_key: cue_id | null}}},
     pins:         [{song_id, revision_id, revision_digest}]}

`supersedes`, `seq` and the working `candidate_id` are the refinements of ADR 0043 section 5 that the retained records need to
reconstruct lineage, ordering and the ONE current working candidate (D6); every list is ordered by (song, seq/index) so the bytes are
canonical. A Full archive of songs carries no `pins` (a pin belongs to a published build, T3). The documents the block names are
ordinary archive assets (their digests are in the song dependency lists and the asset table), never embedded in the block."""
from ..domain import capabilities as CAP
from ..store import timing_records as TR

KEYS = ('profiles', 'candidates', 'observations', 'working', 'pins')
CAPABILITY = CAP.ADAPTIVE_TIMING        # an archive carrying a timing block requires it (never added to PLAYBACK_CAPABILITIES)


def block(songs: dict, pins=()) -> dict:
    """The block for `songs` ({song_id: TimingSong}); `pins` is [(song_id, revision_id, revision_digest)] (a Performance archive)."""
    out = {k: [] for k in KEYS}
    out['working'] = {}
    for sid in sorted(songs):
        ts = songs[sid]
        for r in sorted(ts.revisions, key=lambda r: r.index):
            out['profiles'].append({'song_id': sid, 'revision_id': r.revision_id, 'index': r.index, 'revision_digest': r.revision_digest,
                                    'profile_digest': r.profile_digest, 'state': r.state, 'supersedes': r.supersedes})
        for c in sorted(ts.candidates, key=lambda c: c.seq):
            out['candidates'].append({'song_id': sid, 'candidate_id': c.candidate_id, 'digest': c.digest, 'based_on': c.based_on,
                                      'seq': c.seq})
        for o in sorted(ts.observations, key=lambda o: o.seq):
            out['observations'].append({'song_id': sid, 'digest': o.digest, 'run_id': o.run_id, 'seq': o.seq})
        if ts.current is not None:
            out['working'][sid] = {'candidate_id': ts.current, 'cues': dict(ts.working)}
    out['pins'] = [{'song_id': s, 'revision_id': r, 'revision_digest': d} for s, r, d in sorted(pins)]
    return out


def documents(songs: dict) -> dict:
    """{song_id: set of timing document digests} the block names (profiles, revisions, candidates, observations)."""
    return {sid: set(ts.digests()) for sid, ts in songs.items()}


def references(songs: dict) -> int:
    """Logical timing document REFERENCES: one per observation, one per candidate, two per revision (profile and revision document).
    Independent of physical deduplication."""
    return sum(len(t.observations) + len(t.candidates) + 2 * len(t.revisions) for t in songs.values())


def records(songs: dict) -> int:
    """Timing RECORDS the block represents (profiles + candidates + observations + working associations)."""
    return sum(len(t.observations) + len(t.candidates) + len(t.revisions) + (1 if t.current is not None else 0) for t in songs.values())
