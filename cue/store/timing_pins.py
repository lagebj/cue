"""Published timing dependencies of a build (V4T T3; ADR 0043 sections 2a, 6 and 11.2): a mixin of `Store`.

A published build may pin, for each of its songs, ONE exact approved logical revision `{song_id, revision_id, revision_digest}`. The
pin is chosen by the caller and by nobody else: nothing here selects the latest observation, the current candidate, the newest
approved revision, a suggested profile, an earlier revision or a replacement for a missing one. A pin is verified, every time it matters,
by ONE implementation (`_verify_pin`, the T1 `verify_published_pin`) through the complete chain

    published build -> the exact song revision the build holds -> the logical approved revision (the catalog record) ->
    the immutable revision document -> the immutable profile document

and the same function serves publication, activation, rollback, `prepare`, `verify()` and the retention inspection of every open or
recovery. A failure is reported and the build is not ready; nothing is reinterpreted, repaired, reassociated or replaced, and timing-free
playback is never offered instead.

A pin changes nothing it does not own: no audio object is copied or regenerated, no earlier revision, build or selection changes, and a
build without a pin is the format 1 document byte for byte. The two documents of every pin are retention roots of the build that names
them (`BuildRecord.digests`, one authoritative catalog commit with the build)."""
from ..archive import viability as V
from ..domain import timing as T
from ..domain.model import ID_PATTERN
from . import errors as E
from . import fsio
from . import layout as L
from . import schema as S
from .errors import StoreError


def _refuse(reason: str, message: str, code: str = E.TIMING_PIN_INVALID, **detail) -> StoreError:
    return StoreError(code, message, {'reason': reason, **detail})


class TimingPins:
    # -- the one verification of a pin -------------------------------------------------------------------------------
    def _pin_bytes(self, cat: S.Catalog, digest: str, kind: str):
        """The bytes of a retained timing document, or None (missing, unrecorded, of another category, unreadable or over its bound)."""
        info = cat.objects.get(digest)
        if info is None or info.category != L.TIMING_CATEGORY:
            return None
        try:
            return fsio.read_bounded(self.objects.path(digest), T.BYTE_LIMITS[kind])
        except (OSError, StoreError):
            return None

    def _verify_pin(self, cat: S.Catalog, library, song_revision_id: str, pin: S.PinnedRevision) -> None:
        """Raise `T.TimingError` unless the pin verifies completely against `library` (the self-contained library of the build: the exact
        song revisions it holds). The authoritative logical record is the catalog's, and the pin must agree with it in every identity."""
        rec = cat.timing.song(pin.song_id).revision(pin.revision_id) if cat.timing is not None else None
        logical = None if rec is None else T.LogicalRevision(pin.song_id, rec.revision_id, rec.revision_digest, rec.profile_digest)
        if logical is not None and logical.profile_digest != pin.profile_digest:
            raise T.TimingError(T.IDENTITY_MISMATCH, 'profile_digest', 'the pin names another profile than the logical revision')
        T.verify_published_pin(pin=T.PublishedTimingPin(pin.song_id, pin.revision_id, pin.revision_digest), logical=logical,
                               revision_bytes=self._pin_bytes(cat, pin.revision_digest, T.REVISION),
                               profile_lookup=lambda d: self._pin_bytes(cat, d, T.PROFILE) if d == pin.profile_digest else None,
                               library=library, song_revision_id=song_revision_id)

    def _observe_pin_documents(self, pb) -> bool:
        """Verify the CONTENT of both documents of every pin of `pb` through the store's one integrity observation (`_observe`: read, hash,
        size) and, when the bytes are intact, that each is a valid canonical document of its kind. Whatever is learned belongs to the content
        identity and is propagated by the caller's `_flush_observations` to EVERY retained build that names the digest (shared documents are
        stored once, so one discovery concerns all of them). Returns True when verification could not be performed (not damage). It reads
        only at preparation, activation and verification, never in a playback path, and the bytes of an intact document are decoded once."""
        unavailable = False
        for p in pb.pins:
            for digest, kind in ((p.revision_digest, T.REVISION), (p.profile_digest, T.PROFILE)):
                info = self.catalog.objects.get(digest)
                if info is None or info.category != L.TIMING_CATEGORY:
                    continue                      # not a content failure: the chain check reports a missing record as this build's own
                code = self._observe(digest, info.size)
                if code is None:
                    data = self._pin_bytes(self.catalog, digest, kind)
                    try:
                        if data is None:
                            raise T.TimingError(T.DOCUMENT_MISSING, 'document', 'unreadable')
                        T.decode_document(data, expected_kind=kind)
                    except T.TimingError as e:
                        if data is not None:
                            self._pending_obs[digest] = E.TIMING_DOCUMENT_INVALID
                            continue
                        self._pending_obs[digest] = E.OBJECT_UNREADABLE
                        code = E.OBJECT_UNREADABLE
                if code == E.OBJECT_UNREADABLE:
                    unavailable = True
        return unavailable

    def _pin_findings(self, pb) -> list:
        """(subject, why) for every pin of a retained build that does not verify NOW (re-read from the bytes; never remembered)."""
        out = []
        revs = {e.song_id: e.revision.revision_id for e in pb.build.entries}
        if pb.pins and self.catalog.timing is None:
            return [(f'build:{pb.build_id}', 'FORMAT_1_STORE')]
        for p in pb.pins:
            try:
                self._verify_pin(self.catalog, pb.snapshot, revs[p.song_id], p)
            except T.TimingError as e:
                out.append((f'build:{pb.build_id}', e.code))
            except Exception as e:                                  # an unforeseen failure is a failure to verify, never a pass
                out.append((f'build:{pb.build_id}', e.__class__.__name__))
        return out

    # -- the explicit request ----------------------------------------------------------------------------------------
    def _resolve_pins(self, cat: S.Catalog, build, snapshot_library, request) -> tuple:
        """The exact pins a publication requested, verified (never defaulted, never repaired). `request` is None (timing-independent:
        no pin) or a sequence with ONE entry per song it names: a `T.PublishedTimingPin`, or `(song_id, None)` for the explicit choice of
        no timing for that song. Refusals are `TIMING_PIN_INVALID` (detail.reason) before anything is created."""
        if request is None:
            return ()
        if isinstance(request, (str, bytes, dict)) or not hasattr(request, '__iter__'):
            raise _refuse('MALFORMED_REQUEST', 'the timing selection of a publication is a sequence of pins')
        items = list(request)
        held = {e.song_id: e.revision for e in build.entries}
        if len(items) > len(held):
            raise _refuse('DUPLICATE_PIN', 'a publication names more timing choices than it has songs')
        seen, pins = set(), []
        for it in items:
            if isinstance(it, T.PublishedTimingPin):
                sid, pin = it.song_id, it
            elif isinstance(it, tuple) and len(it) == 2 and type(it[0]) is str and it[1] is None and ID_PATTERN.fullmatch(it[0]):
                sid, pin = it[0], None
            else:
                raise _refuse('MALFORMED_REQUEST', 'a timing choice is a pin or (song_id, None)')
            if sid in seen:
                raise _refuse('DUPLICATE_PIN', 'a song has more than one timing choice in this publication', song_id=sid)
            seen.add(sid)
            if sid not in held:
                raise _refuse('SONG_NOT_IN_BUILD', 'a timing choice names a song the published build does not contain', song_id=sid)
            if pin is None:
                continue
            if cat.timing is None:
                raise StoreError(E.TIMING_NOT_ENABLED, 'timing knowledge is not enabled in this store; a publication never makes the '
                                 'explicit one-way transition', {'reason': 'NOT_ENABLED'})
            rec = cat.timing.song(sid).revision(pin.revision_id)
            if rec is None:
                other = any(s != sid and cat.timing.song(s).revision(pin.revision_id) is not None for s in cat.timing.songs)
                raise _refuse('SONG_ASSOCIATION_MISMATCH' if other else 'REVISION_UNKNOWN',
                              'the revision is not a retained approved revision of this song', song_id=sid)
            if rec.revision_digest != pin.revision_digest:
                raise _refuse(T.DIGEST_MISMATCH, 'the revision digest is not the retained identity of that revision', song_id=sid)
            if rec.state != 'approved':      # a retired revision is never newly pinned (ADR 0043 6): "return" approves it again, as a new logical revision
                raise _refuse('REVISION_RETIRED', 'a retired revision cannot be pinned by a new publication', song_id=sid)
            p = S.PinnedRevision(sid, rec.revision_id, rec.revision_digest, rec.profile_digest)
            try:
                self._verify_pin(cat, snapshot_library, held[sid].revision_id, p)
            except T.TimingError as e:
                raise _refuse(e.code, 'the pinned revision does not verify against the exact song revision of this build',
                              song_id=sid) from e
            pins.append(p)
        return tuple(sorted(pins, key=lambda p: p.song_id))

    # -- Performance admission (the build's own indivisible scope) -------------------------------------------------------
    def _guard_performance(self, cat: S.Catalog, pb) -> None:
        """A build that pins timing is ONE indivisible performance: it can be exported only as a whole, so the projected immutable build's
        complete Performance export must be structurally recoverable BEFORE the build exists (decision D5, scope 2). It is a newly created
        scope: every dimension must be within its limit, all violations are reported, and a scope that cannot be measured is refused.
        Independent of (and in addition to) the Full scope of each song it includes (F15)."""
        sizes = {d: o.size for d, o in cat.objects.items()}
        try:
            measure = V.measure_performance(cat.library, pb, sizes, cat.timing, store_id=self.store_id)
        except V.NotEvaluable as e:
            raise StoreError(E.BACKUP_NOT_VIABLE, 'the backup viability of this performance cannot be established; no build was created',
                             {'scope': 'performance', 'build_id': pb.build_id, 'reasons': [['*', 'NOT_EVALUABLE']], 'why': str(e)}) from e
        verdict = V.judge(None, measure, songs_limit=V.SONGS_PER_PLAN)          # the operational limit planning enforces (F01), not the format's
        if not verdict.ok:
            raise self._refuse_not_viable('performance', verdict, build_id=pb.build_id, measure=measure.as_dict(),
                                          limits=dict(V.LIMITS, songs=V.SONGS_PER_PLAN))

    # -- reads -------------------------------------------------------------------------------------------------------
    def revision_pins(self) -> dict:
        """{(song_id, revision_id): sorted build ids}: every approved revision a retained build pins. A retained build whose pins cannot be
        read makes the answer unknown, and the caller must not treat that as 'unpinned' (it raises)."""
        with self._mutex:
            self._need_catalog()
            out: dict = {}
            for rec in self.catalog.builds:
                pb, prob = self._load_build(rec.build_id)
                if pb is None:
                    raise StoreError(E.INTEGRITY_FAILED, 'a retained build cannot be read, so its pins are unknown', {'build_id': rec.build_id})
                for p in pb.pins:
                    out.setdefault((p.song_id, p.revision_id), []).append(rec.build_id)
            return {k: sorted(v) for k, v in out.items()}
