"""Store operations on retained timing knowledge (V4T T2; ADR 0043 sections 4.1, 6 and 7).

A mixin of `Store`: every operation is an ORDINARY transaction of the existing machine (staging, durable intent, objects, the
atomic catalog replacement as the one commit point, directory synchronisation, intent clearing, ledger settlement). There is no
timing transaction engine, ledger, writer mutex, fault framework or recovery path of its own.

The store RECEIVES timing documents and logical decisions; it never derives, learns or condenses anything. Only canonical
documents that `cue.domain.timing` accepts are retained, and they are validated against their actual bytes, never by name.

Authority (the store has no mode machine; the caller passes the mode it is running in and the store only DEFENDS the rule):

    enable_timing          management        explicit, idle, fresh revision
    observe                rehearsal         one explicitly completed run = one transaction
    candidate              rehearsal, creative
    approve                rehearsal, creative   explicit, idle, fresh revision, the exact reviewed candidate
    retire, return         rehearsal, creative, management   explicit, idle, fresh revision
    discard                rehearsal, creative, management   explicit, idle, fresh revision
    reset                  management        explicit, idle, fresh revision, a reviewed set of working documents

PERFORMANCE (and any unknown mode) has no timing write path: TIMING_WRITE_FORBIDDEN."""
import io
import os
from types import MappingProxyType

from ..domain import reconstruction as RC
from ..domain import timing as T
from ..archive import viability as V
from ..domain.model import ID_PATTERN
from ..storage.ledger import Request
from . import errors as E
from . import fsio
from . import layout as L
from . import schema as S
from . import timing_records as TR
from .errors import StoreError
from .shared import Admission

MODES = ('performance', 'creative', 'management', 'rehearsal')
SLACK = 16 << 10
_DOC_LIMITS = {T.STRUCTURAL_LIMIT: 'DOCUMENT_STRUCTURE', T.BYTE_LIMIT: 'DOCUMENT_BYTES'}


def _mode(mode, allowed: tuple, what: str) -> str:
    m = getattr(mode, 'value', mode)
    if m not in MODES or m == 'performance' or m not in allowed:
        raise StoreError(E.TIMING_WRITE_FORBIDDEN, f'{what} is not permitted in this mode',
                         {'mode': m if isinstance(m, str) and m in MODES else 'unknown'})
    return m


def _authorised(authorised) -> None:
    if authorised is not True:
        raise StoreError(E.TIMING_REFUSED, 'this operation needs the operator\'s explicit authorisation', {'reason': 'NOT_AUTHORISED'})


def _refuse(reason: str, message: str, code: str = E.TIMING_REFUSED, **detail) -> StoreError:
    return StoreError(code, message, {'reason': reason, **detail})


def _bound(constraint: str, message: str = 'a confirmed timing limit would be exceeded; nothing was changed', **detail) -> StoreError:
    return StoreError(E.TIMING_BOUND_EXCEEDED, message, {'constraint': constraint, **detail})


def _decode(data, kind: str):
    """The document, validated from its ACTUAL bytes (kind, schema, canonical form, relationships, structural and byte bounds)."""
    if not isinstance(data, (bytes, bytearray)):
        raise StoreError(E.TIMING_INVALID, 'a timing document is bytes', {'reason': T.INVALID_TYPE})
    data = bytes(data)
    try:
        return T.decode_document(data, expected_kind=kind), data, T.content_digest(data)
    except T.TimingError as e:
        if e.code in _DOC_LIMITS:
            raise _bound(_DOC_LIMITS[e.code], 'a timing document exceeds its confirmed bound', reason=e.code) from e
        raise StoreError(E.TIMING_INVALID, 'the timing document was refused', {'reason': e.code}) from e


class TimingOps:
    # ------------------------------------------------------------------------------------------------------------
    # guards and reads
    # ------------------------------------------------------------------------------------------------------------
    def _need_timing(self, expected_generation) -> None:
        self._need_writable(evidence=False)
        if self.catalog.timing is None:
            raise _refuse('NOT_ENABLED', 'timing knowledge is not enabled in this store; the explicit one-way transition has not '
                          'been made', E.TIMING_NOT_ENABLED)
        self._need_clean_transactions()
        if type(expected_generation) is not int:
            raise _refuse('REVISION_REQUIRED', 'a fresh expected domain revision is required')
        self._check_generation(expected_generation)

    def _need_clean_transactions(self) -> None:
        """No timing change while transaction evidence is unresolved, uncertain or unreadable: the store's ONE classification
        (`Store._evidence_blocker`, shared by every mutation entry point) reported as a timing refusal."""
        if (why := self._evidence_blocker()) or self._uncertain:
            raise _refuse('UNRESOLVED_TRANSACTION', 'transaction evidence is unresolved, uncertain or unreadable; recover and reconcile '
                          'before changing timing knowledge', why=why)

    def _song(self, song_id: str):
        if not (type(song_id) is str and ID_PATTERN.fullmatch(song_id)):
            raise StoreError(E.INVALID_IDENTITY, 'a song identity is not valid')
        song = next((s for s in self.catalog.library.songs if s.song_id == song_id), None)
        if song is None:
            raise _refuse('SONG_UNKNOWN', 'the song is not retained', E.TIMING_UNKNOWN)
        return song

    def _read_document(self, digest: str, kind: str):
        """A retained timing document, re-read and re-validated: its digest is checked against its bytes, never trusted by name."""
        info = self.catalog.objects.get(digest)
        if info is None or info.category != L.TIMING_CATEGORY:
            raise _refuse('DOCUMENT_UNKNOWN', 'a retained timing document is not recorded', E.INTEGRITY_FAILED)
        try:
            data = fsio.read_bounded(self.objects.path(digest), T.BYTE_LIMITS[kind])
        except (OSError, StoreError) as e:
            raise StoreError(E.INTEGRITY_FAILED, 'a retained timing document cannot be read', {'reason': E.OBJECT_UNREADABLE}) from e
        try:
            T.verify_content_digest(data, digest)
            return T.decode_document(data, expected_kind=kind), data
        except T.TimingError as e:
            raise StoreError(E.INTEGRITY_FAILED, 'a retained timing document is damaged or of the wrong kind', {'reason': e.code}) from e

    def _timing_findings(self, found: dict, known: dict | None = None) -> list:
        """The CURRENT integrity observation of every retained timing root (ADR 0043 D4/F04), as (subject, why) findings; empty means every
        retained timing document and every relationship the catalog records is understood. Nothing is cached, repaired, reinterpreted or
        removed: the documents are re-read and re-verified from the bytes each time, because collection safety rests on THIS reading.
        A digest recorded under two document kinds is a finding even when its bytes are canonical for one of them. `found` is the
        object listing; a missing or wrongly sized object is already reported as such and is not read."""
        tc = self.catalog.timing
        out: list = []
        if tc is None:
            return out
        roles: dict = {}
        for sid, ts in tc.songs.items():
            for kind, digests in ((T.OBSERVATION, (o.digest for o in ts.observations)), (T.CANDIDATE, (c.digest for c in ts.candidates)),
                                  (T.PROFILE, (r.profile_digest for r in ts.revisions)),
                                  (T.REVISION, (r.revision_digest for r in ts.revisions))):
                for d in digests:
                    roles.setdefault(d, set()).add(kind)
        conflicted = {d for d, ks in roles.items() if len(ks) > 1}
        for d in sorted(conflicted):
            out.append((d[:16], 'ROLE_CONFLICT'))
        docs: dict = {}
        raw: dict = {}

        def load(d, kind):
            if d in conflicted or d not in found or found[d] != self.catalog.objects[d].size:
                return None
            if (d, kind) not in docs:
                try:
                    data = fsio.read_bounded(self.objects.path(d), T.BYTE_LIMITS[kind])
                    T.verify_content_digest(data, d)
                    docs[(d, kind)] = T.decode_document(data, expected_kind=kind)
                    raw[(d, kind)] = data
                except (OSError, StoreError, T.TimingError) as e:
                    docs[(d, kind)] = None
                    out.append((d[:16], getattr(e, 'code', None) or e.__class__.__name__))
            return docs[(d, kind)]

        by_id = {x.song_id: x for x in self.catalog.library.songs}
        for sid, ts in sorted(tc.songs.items()):
            song = by_id.get(sid)
            if song is None:
                out.append((sid, 'SONG_UNKNOWN'))
                continue
            for o in ts.observations:
                doc = load(o.digest, T.OBSERVATION)
                if doc is None:
                    continue
                if doc.run.run_id != o.run_id:
                    out.append((o.digest[:16], 'RUN_IDENTITY_MISMATCH'))
                try:
                    self._structure_known(sid, song, doc)
                except StoreError:
                    out.append((o.digest[:16], 'STRUCTURE_UNKNOWN'))
            for c in ts.candidates:
                doc = load(c.digest, T.CANDIDATE)
                if doc is None:
                    continue
                base = None if c.based_on is None else ts.revision(c.based_on)
                if (c.based_on is None) != (doc.lineage.based_on is None) or (base is not None and base.revision_digest != doc.lineage.based_on):
                    out.append((c.digest[:16], 'LINEAGE_MISMATCH'))
                if ts.current == c.candidate_id:
                    keys = tuple(p.key for p in doc.passages)
                    w = ts.working
                    if tuple(sorted(w, key=T._knum)) != keys or any((k == 'p0') != (v is None) for k, v in w.items()):
                        out.append((c.digest[:16], 'WORKING_ASSOCIATION_INVALID'))
            for r in ts.revisions:
                rev = load(r.revision_digest, T.REVISION)
                prof = load(r.profile_digest, T.PROFILE)
                if rev is None or prof is None:
                    continue
                if rev.profile != r.profile_digest:
                    out.append((r.revision_digest[:16], 'PROFILE_MISMATCH'))
                    continue
                # approved MEANING against the retained song it is associated with (F11): the portable structure and cue count must
                # match SOME retained published revision of this song (a historical approval stays valid after later song revisions),
                # through the T1 verification contract; nothing is reinterpreted or adopted from the current structure
                seen = None
                for sr in song.revisions:
                    try:
                        T.verify_approved_meaning(revision_bytes=raw[(r.revision_digest, T.REVISION)],
                                                  expected_revision_digest=r.revision_digest,
                                                  profile_lookup=lambda d, r=r: raw.get((d, T.PROFILE)) if d == r.profile_digest else None,
                                                  library=self.catalog.library, song_id=sid, song_revision_id=sr.revision_id,
                                                  expected_profile_digest=r.profile_digest)
                        seen = None
                        break
                    except T.TimingError as e:
                        if seen is None or seen == T.STRUCTURE_MISMATCH:
                            seen = e.code
                else:
                    if not song.revisions:
                        seen = T.UNKNOWN_SONG_REVISION
                if seen is not None:
                    out.append((r.revision_digest[:16], seen))
        for rec in self.catalog.builds:        # every retained build's published timing dependency, against the build's OWN song revision (T3)
            pb, _ = self._load_build(rec.build_id)
            if pb is not None and pb.pins:
                out.extend(self._pin_findings(pb, None, {d: None for d in found} if known is None else known))   # never hashes or records here
        return out

    def _check_working(self, song, assoc, passages) -> dict:
        """The working association of a candidate: exactly the candidate's passage keys, p0 (when present) to null, every other
        passage to a cue of this song. Pure shape and identity; what a cue MEANS is decided at approval, against an exact revision."""
        keys = tuple(p.key for p in passages)
        if not isinstance(assoc, dict):
            raise StoreError(E.TIMING_INVALID, 'the working association must be a mapping of passage keys to cues',
                             {'reason': T.INVALID_TYPE})
        for k in assoc:                     # every externally supplied key is validated BEFORE it is sorted, converted or looked up (F13)
            try:
                T._key(k, 'association key')
            except T.TimingError as e:
                raise StoreError(E.TIMING_INVALID, 'a working association names an invalid passage key', {'reason': e.code}) from e
        if tuple(sorted(assoc, key=T._knum)) != keys:
            raise StoreError(E.TIMING_INVALID, 'the working association must name exactly the candidate\'s passages',
                             {'reason': T.INVALID_ASSOCIATION})
        cues = {c.cue_id for r in song.revisions for c in r.cues} | ({c.cue_id for c in song.draft.cues} if song.draft else set())
        out = {}
        for k in keys:
            v = assoc[k]
            if (k == 'p0') != (v is None) or (v is not None and not (isinstance(v, str) and v in cues)):
                raise StoreError(E.TIMING_INVALID, 'a working association names no cue of this song, or a whole-song passage is mapped',
                                 {'reason': T.INVALID_ASSOCIATION, 'passage': k})
            out[k] = v
        return out

    # ------------------------------------------------------------------------------------------------------------
    # the one commit
    # ------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _admit_timing_catalog(size: int) -> None:
        """The ONE timing admission ceiling (8 MiB engineering target, 16 MiB admission, 32 MiB readable): every timing-dependent commit,
        a publication that pins timing included, is judged against the ACTUAL encoded projected catalog. Refused before anything is written."""
        if size > T.CATALOG_ADMISSION_CEILING_BYTES:
            raise _bound(TR.CATALOG_ADMISSION_CEILING, 'the catalog would pass its timing admission ceiling', bytes=size,
                         limit=T.CATALOG_ADMISSION_CEILING_BYTES)

    def _commit_timing(self, kind: str, new_cat: S.Catalog, docs: dict, *, check_timing: bool = True, song_id: str | None = None) -> S.Catalog:
        """Commit `new_cat` (generation + 1, its object records already updated) and the new documents `docs` {digest: bytes}.
        Everything is decided BEFORE the commit point: bounds, the catalog admission ceiling, readability, storage admission of the
        ACTUAL footprint. Atomic: the old catalog stands until one rename. Called with the mutex and the writers lock held."""
        from .store import _Uncertain
        cat = self.catalog
        data = S.encode_catalog(new_cat)
        if check_timing and new_cat.timing is not None:
            if (c := TR.bounds_problem(new_cat.timing)) is not None:
                raise _bound(c)
        if kind != 'commit':
            self._admit_timing_catalog(len(data))
        self._check_readable(data, S.decode_catalog, self.store_id)
        if song_id is not None:
            self._check_viability(cat, new_cat, song_id)
        novel = {d: b for d, b in docs.items() if d not in cat.objects}
        for d in docs:
            if d in cat.objects and cat.objects[d].category != L.TIMING_CATEGORY:
                raise StoreError(E.TIMING_INVALID, 'the document is already retained as other material',
                                 {'reason': 'IDENTITY_COLLISION'})
        for d in docs:                                   # a reused document must be intact: reuse is hash-verified, never assumed
            if d in cat.objects:
                code = self.objects.verify(d, cat.objects[d].size)
                if code:
                    raise StoreError(E.INTEGRITY_FAILED, 'a retained timing document that this change reuses is not intact',
                                     {'reason': code})
        old_len = len(S.encode_catalog(cat))
        need_cat = max(0, L.alloc(len(data)) - L.alloc(old_len))
        final_novel = sum(L.alloc(len(b)) for b in novel.values())
        staged_all = sum(L.alloc(len(b)) for b in docs.values())
        intent_alloc = 2 * L.alloc(4096)
        fin = final_novel + need_cat
        peak = fin + staged_all + L.alloc(len(data)) + intent_alloc + 4 * L.ALLOC_BLOCK
        before = (cat.generation, self.selection.seq if self.selection else 0)
        digests = tuple(sorted(docs))
        with Admission(self.shared, [Request(L.TIMING_CATEGORY, fin, peak, 'temporary')]) as adm:
            txn, sdir = self._begin_in(adm)
            pre: dict = {}
            try:
                self._write_intent(S.Intent(txn, kind, before[0], before[1]), sdir, 'intent')
                staged = []
                for k, (d, b) in enumerate(sorted(docs.items())):
                    staged.append(self.objects.ingest(io.BytesIO(b), sdir, f'doc-{k}', max_bytes=len(b), expected_digest=d,
                                                      expected_size=len(b)))
                self._write_intent(S.Intent(txn, kind, before[0], before[1], digests), sdir, 'intent2')
                adm.recheck(0, self._remaining(adm, sum(L.alloc(st.size) for st in staged)))
                grown = 0
                for st in staged:
                    dest = self.objects.path(st.digest)
                    old_phys = fsio.physical_bytes(dest) if fsio.kind(dest) == 'file' else 0
                    pre.setdefault(st.digest, (L.TIMING_CATEGORY, fsio.kind(dest) is not None or st.digest in cat.objects, old_phys))
                    res = self.objects.publish(st, check=self._observe_now)
                    if res != 'reused':
                        grown += max(0, L.alloc(st.size) - old_phys)
                if staged:
                    self.objects.sync()
                adm.recheck(0, L.alloc(len(data)) + 2 * L.ALLOC_BLOCK)
                self.fault('catalog.before')
                self._commit_point(self._p(L.CATALOG), data, sdir, 'catalog')
            except _Uncertain as u:
                raise self._uncertain_outcome(u, txn, f'timing {kind}', adm, before) from u
            except Exception as e:                        # PRE-commit only
                res = self._failed_residue(txn, sdir, [], pre=pre, new_category=L.TIMING_CATEGORY)
                self._abort(adm, None if res is None else [res])
                if isinstance(e, OSError):
                    raise self._wrap_oserror(e) from e
                raise
            self.catalog = new_cat                         # committed and durable: nothing below can reach a pre-commit handler
            left = self._after_commit(txn, sdir)
            self._settle(adm, [(grown + need_cat, 0)], left)
        self._diagnostics()
        return self.catalog

    # -- backup viability (ADR 0043 section 11): decided BEFORE the commit point, on the projected state ------------------------------
    def _viability_measure(self, cat: S.Catalog, ids, projected=None) -> V.Measure:
        sizes = {d: o.size for d, o in cat.objects.items()}
        try:
            required, reserved = self._inherited_capabilities(list(ids), cat, projected)      # the capability provenance a Full export carries
        except StoreError as e:
            raise V.NotEvaluable(f'capability provenance is unknown ({e.code})') from e
        try:
            per_song = {sid: self._inherited_capabilities([sid], cat, projected) for sid in dict.fromkeys(ids)}   # D-T5-5: carried PER SONG (Full)
        except StoreError as e:
            raise V.NotEvaluable(f'capability provenance is unknown ({e.code})') from e
        return V.measure(cat.library, ids, sizes, cat.timing if cat.timing is not None else None, store_id=self.store_id, required=required,
                         reserved=reserved, per_song=per_song if cat.timing is not None else None)

    def _refuse_not_viable(self, scope: str, verdict, **extra) -> StoreError:
        return StoreError(E.BACKUP_NOT_VIABLE, 'the projected retained state could not be backed up within the confirmed bounds; '
                          'nothing was changed', {'scope': scope, **extra, **verdict.as_dict()})

    def _check_viability(self, old: S.Catalog, new: S.Catalog, song_id: str) -> None:
        """The ADMISSION SCOPE is the affected song's own complete Full dependency closure (decision D5). An editable setlist is NOT an
        indivisible scope: a Full setlist may be backed up in several independently complete groups (T5), so a setlist larger than one
        archive never refuses a timing change while every song stays recoverable on its own. Each dimension is judged independently;
        an already oversized song may not worsen, an improving change is allowed, and a scope that cannot be measured is refused
        (fail closed). The immutable published build's Performance closure joins the scopes when T3 pins timing."""
        scopes = [('song', [song_id], V.SONGS_PER_PLAN)]
        for scope, ids, limit in scopes:
            try:
                after = self._viability_measure(new, ids)
                before = self._viability_measure(old, ids)
            except V.NotEvaluable as e:
                raise StoreError(E.BACKUP_NOT_VIABLE, 'the backup viability of the projected state cannot be established; '
                                 'nothing was changed', {'scope': scope, 'reasons': [['*', 'NOT_EVALUABLE']], 'why': str(e)}) from e
            verdict = V.judge(before, after, songs_limit=limit)
            if not verdict.ok:
                raise self._refuse_not_viable(scope, verdict)

    @staticmethod
    def _dependency_signature(cat: S.Catalog, song) -> tuple:
        """What a song's complete Full backup depends on, from the PROJECTED catalog: the song (every revision and the draft), every
        referenced asset record (identity, name and every other metadata field) and the retained size of each referenced content.
        Timing records and capability provenance are separate inputs that a library edit does not change (it adds no build)."""
        ids = {l.asset_id for r in song.revisions for c in r.cues for l in c.layers}
        ids |= {l.asset_id for c in (song.draft.cues if song.draft else ()) for l in c.layers}
        assets = tuple(sorted((a for a in cat.library.assets if a.asset_id in ids), key=lambda a: a.asset_id))
        sizes = tuple(sorted((a.digest.value, cat.objects[a.digest.value].size if a.digest.value in cat.objects else None) for a in assets))
        return song, assets, sizes

    def _guard_library_for_timing(self, old: S.Catalog, new: S.Catalog) -> None:
        """A library edit may not bypass the timing rules (F10C). A song that holds timing knowledge may not be removed, and every such
        song whose complete Full dependency closure CHANGED in the projected state (its revisions or draft, ANY referenced asset record
        or size, not only the Song record) is judged on its own scope: it may not become unrecoverable or worsen an oversized
        dimension. Songs whose closure is unchanged are never evaluated, so an unrelated oversized song never blocks the edit; an editable
        setlist is not a scope. Operations on songs without timing keep V4.3 behaviour."""
        if old.timing is None:
            return
        before = {s.song_id: s for s in old.library.songs}
        after = {s.song_id: s for s in new.library.songs}
        for sid, ts in sorted(old.timing.songs.items()):
            if ts.empty:
                continue
            if sid not in after:
                raise StoreError(E.DESTRUCTIVE_TRANSITION, 'a song that holds timing knowledge cannot be removed by a library edit',
                                 {'violations': [f'SONG_REMOVED {sid}'], 'reason': 'HAS_TIMING_KNOWLEDGE'})
            if self._dependency_signature(old, before[sid]) == self._dependency_signature(new, after[sid]):
                continue
            try:
                verdict = V.judge(self._viability_measure(old, [sid]), self._viability_measure(new, [sid]))
            except V.NotEvaluable as e:
                raise StoreError(E.BACKUP_NOT_VIABLE, 'the backup viability of the edited song cannot be established',
                                 {'scope': 'song', 'song_id': sid, 'reasons': [['*', 'NOT_EVALUABLE']], 'why': str(e)}) from e
            if not verdict.ok:
                raise self._refuse_not_viable('song', verdict, song_id=sid)

    def _guard_build_for_timing(self, old: S.Catalog, new: S.Catalog, bid: str, build, caps, reserved) -> None:
        """Publication and restoration add a build, and a build's capability provenance is inherited by every song it includes (F15). The
        PROJECTED build (nothing is written yet; the constructed representation is counted as if retained) is therefore an input to
        the complete Full scope of every timing-bearing song it includes: such a song may not become unrecoverable or worsen an
        oversized dimension (ADR 0043 11.2), judged per dimension against the state before the operation. Songs without timing and
        songs the build does not include are never evaluated. This is individual-song Full admission; admission of the build's own
        Performance closure with timing pins is T3."""
        if old.timing is None:
            return
        projected = (bid, tuple(e.song_id for e in build.entries), tuple(caps), dict(reserved or {}))
        existing = {s.song_id for s in old.library.songs}
        for sid in sorted({e.song_id for e in build.entries}):
            ts = old.timing.songs.get(sid)
            if ts is None or ts.empty or sid not in existing:
                continue
            try:
                b, a = self._viability_measure(old, [sid]), self._viability_measure(new, [sid], projected)
                verdict = V.judge(b, a)
            except V.NotEvaluable as e:
                raise StoreError(E.BACKUP_NOT_VIABLE, 'the backup viability of an included song cannot be established',
                                 {'scope': 'song', 'song_id': sid, 'reasons': [['*', 'NOT_EVALUABLE']], 'why': str(e)}) from e
            if not verdict.ok:
                raise self._refuse_not_viable('song', verdict, song_id=sid, cause='BUILD_PROVENANCE', before_measure=b.as_dict(),
                                              projected_measure=a.as_dict(), limits=dict(V.LIMITS))

    def _after_removal(self, outcome: dict | None = None) -> None:
        """Working documents that no root names any more are ordinary unreferenced objects: collected by the existing recovery (which refuses
        to collect at all unless every root is understood). Total: it can only leave residue behind. `outcome` (optional, owned by the caller)
        receives THIS call's recovery report (`report`) or the error that stopped it (`error`): the operation-specific result, never shared
        mutable state. Which of the caller's documents were really removed is the caller's to establish from the objects themselves."""
        try:
            rep = self.recover()
            if outcome is not None:
                outcome['report'] = rep
        except Exception as e:
            if outcome is not None:
                outcome['error'] = type(e).__name__
            self._note_cleanup_failure('timing collection', e)

    def _with_timing(self, new_timing: TR.TimingCatalog, docs: dict, removed=()) -> S.Catalog:
        cat = self.catalog
        objects = dict(cat.objects)
        for d, b in docs.items():
            objects.setdefault(d, S.ObjectInfo(len(b), L.TIMING_CATEGORY))
        out = S.Catalog(cat.store_id, cat.generation + 1, cat.library, MappingProxyType(objects), cat.builds, cat.pins,
                        cat.extensions, new_timing)
        keep = S.root_digests(out)
        objects = {d: o for d, o in sorted(objects.items()) if d in keep}
        return S.Catalog(out.store_id, out.generation, out.library, MappingProxyType(objects), out.builds, out.pins,
                         out.extensions, out.timing)

    # ------------------------------------------------------------------------------------------------------------
    # the explicit, one-way format transition (ADR 0043 4.1)
    # ------------------------------------------------------------------------------------------------------------
    def enable_timing(self, *, mode, authorised, idle, expected_generation) -> S.Catalog:
        """The explicit transition from store format 1 to format 2. An ORDINARY format 1 `commit` transaction whose new catalog is
        semantically identical (same library, objects, builds, pins, extensions) with an empty `timing` section and generation + 1.
        It writes no object, build, selection or evidence, copies no audio and starts nothing. Only after its confirmed durability
        may any timing intent or document exist. There is no way back."""
        _mode(mode, ('management',), 'enabling timing knowledge')
        _authorised(authorised)
        with self._mutex, self.shared.writers:
            self._need_writable(evidence=False)
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'the appliance is not safely idle')
            cat = self.catalog
            if cat.timing is not None:
                raise _refuse('ALREADY_ENABLED', 'timing knowledge is already enabled; the transition is made once')
            if type(expected_generation) is not int:
                raise _refuse('REVISION_REQUIRED', 'a fresh expected domain revision is required')
            self._check_generation(expected_generation)
            self._need_clean_transactions()
            if (why := self._understood()) or self.state == 'unavailable':
                raise _refuse('ROOTS_NOT_UNDERSTOOD', 'a retention root is not understood: ' + str(why))
            new = S.Catalog(cat.store_id, cat.generation + 1, cat.library, cat.objects, cat.builds, cat.pins, cat.extensions,
                            TR.TimingCatalog(archival=TR.ArchivalLedger()))      # F17: a store born at the transition has a complete, empty archival history
            return self._commit_timing('commit', new, {}, check_timing=False)

    # ------------------------------------------------------------------------------------------------------------
    # observe and candidate
    # ------------------------------------------------------------------------------------------------------------
    def _structure_known(self, song_id: str, song, obs) -> None:
        """The observation names a structure; it must be one this song has had (any retained PUBLISHED revision). The observation is
        never reinterpreted as an observation of the latest structure: attribution stays what its bytes say."""
        ctx = obs.attribution.context
        for r in song.revisions:
            try:
                st = T.song_revision_structure(self.catalog.library, song_id, r.revision_id)
            except T.TimingError:
                continue
            if st.digest == ctx.structure and st.cue_count == ctx.cue_count:
                return
        raise _refuse('STRUCTURE_UNKNOWN', 'the observation was made against a structure this song has never had', E.TIMING_STALE)

    def _new_candidate(self, ts: TR.TimingSong, song, candidate, based_on, working, seq: int):
        doc, data, digest = _decode(candidate, T.CANDIDATE)
        if any(c.digest == digest for c in ts.candidates):
            raise _refuse('DUPLICATE_CANDIDATE', 'this candidate version is already retained')
        if based_on is not None:
            rev = ts.revision(based_on)
            if rev is None:
                raise _refuse('BASE_UNKNOWN', 'the candidate is based on a revision this song does not retain', E.TIMING_UNKNOWN)
            if doc.lineage.based_on != rev.revision_digest:
                raise _refuse('BASE_MISMATCH', 'the candidate names a different base than the one recorded', E.TIMING_STALE)
        elif doc.lineage.based_on is not None:
            raise _refuse('BASE_MISMATCH', 'the candidate names a base but none was recorded', E.TIMING_STALE)
        w = self._check_working(song, working, doc.passages)
        rec = TR.CandidateRecord(L.new_id(), digest, based_on, seq)
        return rec, data, digest, w

    def observe(self, song_id: str, observation, *, candidate=None, working=None, based_on: str | None = None, mode, authorised,
                expected_generation) -> S.Catalog:
        """Retain ONE compact observation of an explicitly completed run and, when the learning layer supplies it, the evolved
        candidate version and its working association, in ONE transaction. The store never trims, condenses or generates: over a
        bound it refuses (TIMING_BOUND_EXCEEDED) and changes nothing."""
        _mode(mode, ('rehearsal',), 'retaining an observation')
        _authorised(authorised)
        with self._mutex, self.shared.writers:
            self._need_timing(expected_generation)
            cat = self.catalog
            song = self._song(song_id)
            obs, odata, odigest = _decode(observation, T.OBSERVATION)
            ts = cat.timing.song(song_id)
            if any(o.digest == odigest or o.run_id == obs.run.run_id for o in ts.observations):
                raise _refuse('DUPLICATE_OBSERVATION', 'this run is already retained')
            self._structure_known(song_id, song, obs)
            seq = cat.generation + 1
            docs = {odigest: odata}
            cands, work, cur, ctx = ts.candidates, ts.working, ts.current, ts.context
            if candidate is not None:
                rec, cdata, cdigest, w = self._new_candidate(ts, song, candidate, based_on, working, seq)
                if cdigest == odigest:
                    raise _refuse('DUPLICATE_DOCUMENT', 'a candidate and an observation cannot be one document')
                docs[cdigest] = cdata
                cands, work, cur = ts.candidates + (rec,), MappingProxyType(w), rec.candidate_id
                ctx = MappingProxyType(TR.context_of(song, cat.library, w))      # D-T5-6: captured WHEN the association is established
            elif candidate is None and (working is not None or based_on is not None):
                raise _refuse('CANDIDATE_MISSING', 'a working association needs the candidate it belongs to')
            new_song = TR.canonical(TR.TimingSong(ts.observations + (TR.ObservationRecord(odigest, obs.run.run_id, seq),), cands, ts.revisions, work, cur, ctx, ts.lineage))
            TR._check_song(new_song, song_id)
            new = self._with_timing(cat.timing.with_song(song_id, new_song), docs)
            return self._commit_timing('observe', new, docs, song_id=song_id)

    def candidate(self, song_id: str, candidate, *, working, based_on: str | None = None, mode, authorised,
                  expected_generation) -> S.Catalog:
        """Retain an immutable candidate version and make it current with its working association. Never approves anything and
        never changes an approved revision."""
        _mode(mode, ('rehearsal', 'creative'), 'retaining a candidate')
        _authorised(authorised)
        with self._mutex, self.shared.writers:
            self._need_timing(expected_generation)
            cat = self.catalog
            song = self._song(song_id)
            ts = cat.timing.song(song_id)
            rec, cdata, cdigest, w = self._new_candidate(ts, song, candidate, based_on, working, cat.generation + 1)
            new_song = TR.canonical(TR.TimingSong(ts.observations, ts.candidates + (rec,), ts.revisions, MappingProxyType(w), rec.candidate_id,
                                     MappingProxyType(TR.context_of(song, cat.library, w)), ts.lineage))       # D-T5-6: captured WHEN the association is established
            TR._check_song(new_song, song_id)
            docs = {cdigest: cdata}
            return self._commit_timing('candidate', self._with_timing(cat.timing.with_song(song_id, new_song), docs), docs, song_id=song_id)

    # ------------------------------------------------------------------------------------------------------------
    # approval, retirement, return
    # ------------------------------------------------------------------------------------------------------------
    @staticmethod
    def profile_from_candidate(candidate: T.CandidateProfile) -> T.ApprovedProfile:
        """The mechanical, lossless mapping of one candidate to the approved profile of the same knowledge: identical passages and
        the provenance the candidate already carries. It judges, weights and learns nothing."""
        lin = candidate.lineage
        return T.ApprovedProfile(T.ApprovedProvenance(lin.algorithm, lin.observation_count, lin.usable_ppt, lin.evidence, lin.sources),
                                 candidate.passages)

    def approve(self, song_id: str, *, song_revision_id: str, candidate_id: str, candidate_digest: str, working, mode, authorised,
                idle, expected_generation) -> S.Catalog:
        """ONE transaction: the profile document and the immutable revision document of an exact reviewed candidate, and the new
        logical revision (new UUID, index + 1, supersedes the previous approved one). The candidate must be the CURRENT one with the
        digest and the working association the operator reviewed; the associations are resolved to cue ordinals against the EXACT
        published song revision named. No earlier revision, build, selection or asset changes."""
        _mode(mode, ('rehearsal', 'creative'), 'approving timing knowledge')
        _authorised(authorised)
        if not all(isinstance(x, str) for x in (song_revision_id, candidate_id, candidate_digest)):
            raise StoreError(E.TIMING_INVALID, 'the song revision, the candidate and its digest must be named exactly',
                             {'reason': 'MALFORMED_REQUEST'})
        with self._mutex, self.shared.writers:
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'the appliance is not safely idle')
            self._need_timing(expected_generation)
            cat = self.catalog
            song = self._song(song_id)
            ts = cat.timing.song(song_id)
            cur = ts.current_candidate
            if cur is None or cur.candidate_id != candidate_id or cur.digest != candidate_digest:
                raise _refuse('CANDIDATE_CHANGED', 'the candidate is not the current candidate the operator reviewed', E.TIMING_STALE)
            if not isinstance(working, dict) or dict(working) != dict(ts.working):
                raise _refuse('WORKING_CHANGED', 'the working association is not the one the operator reviewed', E.TIMING_STALE)
            cand, _ = self._read_document(cur.digest, T.CANDIDATE)
            keys = tuple(p.key for p in cand.passages)
            if (tuple(sorted(ts.working, key=T._knum)) != keys or not all(v is None or isinstance(v, str) for v in ts.working.values())
                    ):
                raise StoreError(E.TIMING_INVALID, 'there is no complete working association for this candidate; establish one first',
                                 {'reason': 'WORKING_INCOMPLETE'})
            try:
                structure = T.song_revision_structure(cat.library, song_id, song_revision_id)
            except T.TimingError as e:
                raise StoreError(E.TIMING_STALE, 'the song revision named is not a published revision of this song',
                                 {'reason': e.code}) from e
            rev = next(r for r in song.revisions if r.revision_id == song_revision_id)
            ordinals = {c.cue_id: i for i, c in enumerate(rev.cues)}
            assoc = []
            for p in cand.passages:
                cue = ts.working[p.key]
                if cue is not None and cue not in ordinals:
                    raise _refuse('WORKING_NOT_IN_REVISION', 'the association names a cue that revision does not have', E.TIMING_STALE,
                                  passage=p.key)
                assoc.append(T.PassageAssociation(p.key, None if cue is None else ordinals[cue]))
            profile = self.profile_from_candidate(cand)
            pdata = T.encode_document(profile)
            pdigest = T.content_digest(pdata)
            doc = T.ApprovedRevisionDocument(pdigest, T.RevisionContext(structure.digest, structure.cue_count), tuple(assoc),
                                             T.RevisionProvenance(cand.lineage.algorithm, cand.lineage.observation_count))
            T.check_associations(doc, profile)
            rdata = T.encode_document(doc)
            rdigest = T.content_digest(rdata)
            T.verify_approved_meaning(revision_bytes=rdata, expected_revision_digest=rdigest, profile_lookup=lambda d: pdata if d == pdigest else None,
                                      library=cat.library, song_id=song_id, song_revision_id=song_revision_id)
            prev = ts.current_approved
            rec = TR.RevisionRecord(L.new_id(), ts.next_index, rdigest, pdigest, cat.generation + 1, 'approved',
                                    prev.revision_id if prev else None)
            new_song = TR.canonical(TR.TimingSong(ts.observations, ts.candidates, ts.revisions + (rec,), ts.working, ts.current, ts.context,
                                     TR.advance_lineage(ts.lineage, rec.index)))
            TR._check_song(new_song, song_id)
            docs = {pdigest: pdata, rdigest: rdata}
            return self._commit_timing('approve', self._with_timing(cat.timing.with_song(song_id, new_song), docs), docs, song_id=song_id)

    def retire(self, song_id: str, revision_id: str, *, mode, authorised, idle, expected_generation) -> S.Catalog:
        """Change one approved revision's applicable STATE in the catalog record: approved to retired. No document, build or
        selection changes; the revision stays retained and its meaning is never invalidated."""
        _mode(mode, ('rehearsal', 'creative', 'management'), 'retiring a revision')
        _authorised(authorised)
        with self._mutex, self.shared.writers:
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'the appliance is not safely idle')
            self._need_timing(expected_generation)
            self._song(song_id)
            cat = self.catalog
            ts = cat.timing.song(song_id)
            r = ts.revision(revision_id) if type(revision_id) is str else None
            if r is None:
                raise _refuse('REVISION_UNKNOWN', 'the revision is not retained', E.TIMING_UNKNOWN)
            if r.state != 'approved':
                raise _refuse('ALREADY_RETIRED', 'the revision is already retired')
            revs = tuple(TR.RevisionRecord(x.revision_id, x.index, x.revision_digest, x.profile_digest, x.seq,
                                           'retired' if x is r else x.state, x.supersedes) for x in ts.revisions)
            new_song = TR.canonical(TR.TimingSong(ts.observations, ts.candidates, revs, ts.working, ts.current, ts.context, ts.lineage))
            return self._commit_timing('retire', self._with_timing(cat.timing.with_song(song_id, new_song), {}), {}, song_id=song_id)

    def return_to_revision(self, song_id: str, revision_id: str, *, song_revision_id: str, mode, authorised, idle,
                           expected_generation) -> S.Catalog:
        """Return to earlier approved knowledge by approving it AGAIN: a new logical revision (new UUID, index + 1) that names the
        very same profile and revision documents, so no bytes are duplicated and the earlier record is never overwritten. Refused
        unless the earlier meaning still verifies against the exact song revision named: knowledge approved against another
        structure is never relabelled as applying to this one."""
        _mode(mode, ('rehearsal', 'creative', 'management'), 'returning to an earlier revision')
        _authorised(authorised)
        with self._mutex, self.shared.writers:
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'the appliance is not safely idle')
            self._need_timing(expected_generation)
            self._song(song_id)
            cat = self.catalog
            ts = cat.timing.song(song_id)
            old = ts.revision(revision_id) if type(revision_id) is str else None
            if old is None:
                raise _refuse('REVISION_UNKNOWN', 'the revision is not retained', E.TIMING_UNKNOWN)
            _, rbytes = self._read_document(old.revision_digest, T.REVISION)
            _, pbytes = self._read_document(old.profile_digest, T.PROFILE)
            try:
                T.verify_approved_meaning(revision_bytes=rbytes, expected_revision_digest=old.revision_digest,
                                          profile_lookup=lambda d: pbytes if d == old.profile_digest else None, library=cat.library,
                                          song_id=song_id, song_revision_id=song_revision_id, expected_profile_digest=old.profile_digest)
            except T.TimingError as e:
                raise StoreError(E.TIMING_STALE, 'the earlier revision does not apply to that song revision',
                                 {'reason': e.code}) from e
            prev = ts.current_approved
            rec = TR.RevisionRecord(L.new_id(), ts.next_index, old.revision_digest, old.profile_digest, cat.generation + 1,
                                    'approved', prev.revision_id if prev else None)
            new_song = TR.canonical(TR.TimingSong(ts.observations, ts.candidates, ts.revisions + (rec,), ts.working, ts.current, ts.context,
                                     TR.advance_lineage(ts.lineage, rec.index)))
            TR._check_song(new_song, song_id)
            return self._commit_timing('approve', self._with_timing(cat.timing.with_song(song_id, new_song), {}), {}, song_id=song_id)

    # ------------------------------------------------------------------------------------------------------------
    # removal of ONE approved revision (ADR 0046 / D-T6-1): explicit, reviewed, MANAGEMENT only, never automatic
    # ------------------------------------------------------------------------------------------------------------
    def _revision_recovery_protection(self, song_id: str, r, covered_by) -> str | None:
        from ..storage import timing_review as TRV
        from . import view as V
        inv = V.inventory_from_snapshot(self._snapshot)
        return TRV.revision_protection(inv, song_id, {f'sha256:{r.revision_digest}' if not r.revision_digest.startswith('sha256:') else r.revision_digest,
                                                       f'sha256:{r.profile_digest}' if not r.profile_digest.startswith('sha256:') else r.profile_digest},
                                       covered_by)

    def remove_revision(self, song_id: str, revision_id: str, *, reviewed, covered_by, mode, authorised, idle, expected_generation,
                        outcome: dict | None = None) -> S.Catalog:
        """Remove ONE approved timing revision record that is not the song's current approved revision and that no retained build pins. The
        revision keeps its number in history: nothing is renumbered, no later revision receives it, and no `supersedes` or candidate
        provenance is rewritten. If a retained record names the removed revision, an explicit marker says it was removed on purpose; the song's
        lineage high-water mark guarantees the number is never reused and the revision cannot return by a later restore. The documents become
        ordinary unreferenced objects collected by the existing, root-understanding recovery (shared documents stay while any root names them).

        `reviewed` is the exact [revision digest, profile digest] pair the operator reviewed; a changed pair is refused (TIMING_STALE).
        `covered_by` names the verified Full receipt the review rested on. PR 40 F10: it is a CLAIM, never a bypass: under the store mutex (the
        same lock every evidence write takes, so no receipt can change between this check and the commit, with or without a generation change) the
        one coverage evaluator must find that very receipt to be the song's CURRENT verified Full recovery covering this revision's documents; any
        other receipt, a Performance archive, a stale or unrecoverable one, or none refuses. The store also refuses everything it can know itself:
        the current revision, any retained build that pins it, a pending transaction."""
        _mode(mode, ('management',), 'removing an approved timing revision')
        _authorised(authorised)
        with self._mutex, self.shared.writers:
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'the appliance is not safely idle')
            self._need_timing(expected_generation)
            self._song(song_id)
            if self._intents:
                raise _refuse('TRANSACTION_PENDING', 'a storage transaction is pending; it must settle first', E.TIMING_STALE)
            cat = self.catalog
            ts = cat.timing.song(song_id)
            r = ts.revision(revision_id) if type(revision_id) is str else None
            if r is None:
                raise _refuse('REVISION_UNKNOWN', 'the revision is not retained', E.TIMING_UNKNOWN)
            if not isinstance(reviewed, (list, tuple)) or sorted(reviewed) != sorted({r.revision_digest, r.profile_digest}):
                raise _refuse('REVIEW_STALE', 'the revision is not what the operator reviewed', E.TIMING_STALE)
            if r is ts.current_approved:
                raise _refuse('CURRENT_APPROVED_REVISION', 'the current approved revision is never removed')
            for _bid, (_entries, pins) in self.snapshot().build_timing.items():
                if any(p.song_id == song_id and p.revision_id == revision_id for p in RC.pins_of(pins)):
                    raise _refuse('PINNED_BY_RETAINED_BUILD', 'a retained published performance uses this revision')
            why = self._revision_recovery_protection(song_id, r, covered_by)
            if why:
                raise _refuse(why, 'a verified Full backup of the song as it is now must cover this approved revision')
            keep = tuple(x for x in ts.revisions if x is not r)
            old = ts.lineage
            allocated = ts.next_index
            marks = {m.revision_id: m for m in (old.removed if old else ())}
            marks[r.revision_id] = TR.RemovedRevision(r.revision_id, r.index, cat.generation + 1)
            named = {x.supersedes for x in keep if x.supersedes} | {c.based_on for c in ts.candidates if c.based_on}
            lineage = TR.Lineage(allocated, tuple(sorted((m for k, m in marks.items() if k in named), key=lambda m: m.index)))
            new_song = TR.canonical(TR.TimingSong(ts.observations, ts.candidates, keep, ts.working, ts.current, ts.context, lineage))
            TR._check_song(new_song, song_id)
            out = self._commit_timing('discard', self._with_timing(cat.timing.with_song(song_id, new_song), {}), {}, song_id=song_id)
        self._after_removal(outcome)
        return out

    # ------------------------------------------------------------------------------------------------------------
    # discard and reset: working data only
    # ------------------------------------------------------------------------------------------------------------
    def discard(self, song_id: str, *, observation: str | None = None, candidate_id: str | None = None, mode, authorised, idle,
                expected_generation, outcome: dict | None = None) -> S.Catalog:
        """Remove ONE working record (an observation by digest, or a candidate version by id). Never an approved revision. If the
        current candidate goes, the working association goes with it (no dangling association survives). The documents become
        ordinary unreferenced objects, collected only by the existing, root-understanding recovery."""
        _mode(mode, ('rehearsal', 'creative', 'management'), 'discarding working timing data')
        _authorised(authorised)
        if (observation is None) == (candidate_id is None):
            raise _refuse('TARGET_REQUIRED', 'name exactly one observation or one candidate')
        with self._mutex, self.shared.writers:
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'the appliance is not safely idle')
            self._need_timing(expected_generation)
            self._song(song_id)
            cat = self.catalog
            ts = cat.timing.song(song_id)
            if observation is not None:
                keep = tuple(o for o in ts.observations if o.digest != observation)
                if len(keep) == len(ts.observations):
                    raise _refuse('OBSERVATION_UNKNOWN', 'that observation is not retained', E.TIMING_UNKNOWN)
                new_song = TR.canonical(TR.TimingSong(keep, ts.candidates, ts.revisions, ts.working, ts.current, ts.context, ts.lineage))
            else:
                keep = tuple(c for c in ts.candidates if c.candidate_id != candidate_id)
                if len(keep) == len(ts.candidates):
                    raise _refuse('CANDIDATE_UNKNOWN', 'that candidate is not retained', E.TIMING_UNKNOWN)
                was_current = ts.current == candidate_id
                # ADR 0043 D6: an older candidate never becomes the working candidate by the removal of the current one
                new_song = TR.canonical(TR.TimingSong(ts.observations, keep, ts.revisions, MappingProxyType({}) if was_current else ts.working,
                                         None if was_current else ts.current, MappingProxyType({}) if was_current else ts.context, ts.lineage))
            TR._check_song(new_song, song_id)
            out = self._commit_timing('discard', self._with_timing(cat.timing.with_song(song_id, new_song), {}), {}, song_id=song_id)
        self._after_removal(outcome)
        return out

    def reset(self, song_id: str, *, reviewed, mode, authorised, idle, expected_generation, outcome: dict | None = None) -> S.Catalog:
        """Remove ALL working timing data of one song (observations, candidate versions, working association). `reviewed` is the
        exact set of working document digests the operator reviewed; a changed set is refused (TIMING_STALE). Approved revisions
        are never removed, and the store stays format 2."""
        _mode(mode, ('management',), 'resetting working timing data')
        _authorised(authorised)
        with self._mutex, self.shared.writers:
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'the appliance is not safely idle')
            self._need_timing(expected_generation)
            self._song(song_id)
            cat = self.catalog
            ts = cat.timing.song(song_id)
            current = sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates})
            if not isinstance(reviewed, (list, tuple)) or not all(isinstance(x, str) for x in reviewed) or sorted(reviewed) != current:
                raise _refuse('REVIEW_STALE', 'the working data is not what the operator reviewed', E.TIMING_STALE)
            if not current:
                raise _refuse('NOTHING_TO_RESET', 'there is no working timing data to remove')
            new_song = TR.canonical(TR.TimingSong((), (), ts.revisions, MappingProxyType({}), None, lineage=ts.lineage))
            out = self._commit_timing('reset', self._with_timing(cat.timing.with_song(song_id, new_song), {}), {}, song_id=song_id)
        self._after_removal(outcome)
        return out
