"""Import/activation profile contracts and reconciliation outcomes (ADR 0017, ADR 0016) as pure functions.

Logical contract only. No profile selector exists in the deployed appliance: the shipped behaviour is the
USB-only profile implemented by cue.ingest, which these functions describe but do not drive. Nothing here
persists, stages, activates or plays anything.
"""
from dataclasses import dataclass
from enum import Enum

from .model import Build, ContentDigest, closure_asset_ids, validate_build

CLOSURE_CODES = ('DANGLING_ASSET', 'INCONSISTENT_CLOSURE')


class ActivationProfile(str, Enum):
    USB_ONLY = 'usb_only'
    PREPARED_SHOW = 'prepared_show'

    @classmethod
    def default(cls) -> 'ActivationProfile':
        return cls.USB_ONLY


class Disposition(str, Enum):
    ACTIVATE = 'activate'                      # USB-only, idle: validated import activates silently
    DEFER_UNTIL_IDLE = 'defer_until_idle'      # USB-only, playing: never interrupts; activates silently when idle
    STAGE_ONLY = 'stage_only'                  # prepared show: staged, never replaces the selected show

    @property
    def starts_audio(self) -> bool:
        return False                           # no import disposition ever starts audio

    @property
    def replaces_selected_show(self) -> bool:
        return self in (Disposition.ACTIVATE, Disposition.DEFER_UNTIL_IDLE)


def import_disposition(profile: ActivationProfile, *, playback_active: bool) -> Disposition:
    if profile is ActivationProfile.USB_ONLY:
        return Disposition.DEFER_UNTIL_IDLE if playback_active else Disposition.ACTIVATE
    return Disposition.STAGE_ONLY


@dataclass(frozen=True)
class Decision:
    accepted: bool
    reason: str | None = None


def apply_staged(profile: ActivationProfile, *, playback_active: bool) -> Decision:
    """Explicit apply of a staged setlist: prepared show only, idle only."""
    if profile is not ActivationProfile.PREPARED_SHOW:
        return Decision(False, 'PROFILE_HAS_NO_APPLY')
    return Decision(False, 'NOT_IDLE') if playback_active else Decision(True)


@dataclass(frozen=True)
class Readiness:
    ready: bool
    reason: str | None = None
    detail: tuple[str, ...] = ()


def selected_build_readiness(build: Build | None, present: dict[str, ContentDigest]) -> Readiness:
    """READY only when the selected build is a structurally valid, playable and fully available snapshot;
    otherwise an explicit NOT READY. Judged on the layers' actual dependency closure, never on the declared
    asset collection alone, and through the same `validate_build` that manifest loading and dumping use.
    Never substitutes another show."""
    if build is None:
        return Readiness(False, 'NO_SELECTED_BUILD')
    if not isinstance(build, Build):
        return Readiness(False, 'BUILD_INVALID', ('MALFORMED',))
    if isinstance(build.entries, tuple) and not build.entries:
        return Readiness(False, 'EMPTY_BUILD')
    problems = validate_build(build)
    closure = tuple(sorted({v.code for v in problems if v.code in CLOSURE_CODES}))
    other = tuple(sorted({v.code for v in problems if v.code not in CLOSURE_CODES}))
    if other:
        return Readiness(False, 'BUILD_INVALID', other)
    if closure:
        return Readiness(False, 'INCOMPLETE_CLOSURE', closure)
    if build.playable_cue_count() == 0:     # songs may be empty; a show still needs one cue to trigger
        return Readiness(False, 'NO_PLAYABLE_CUES')
    needed = [a for a in build.assets if a.asset_id in set(closure_asset_ids(build.entries))]
    missing = tuple(a.asset_id for a in needed if a.asset_id not in present)
    if missing:
        return Readiness(False, 'ASSET_MISSING', missing)
    corrupt = tuple(a.asset_id for a in needed if present[a.asset_id] != a.digest)
    if corrupt:
        return Readiness(False, 'ASSET_CORRUPT', corrupt)
    return Readiness(True)


class Outcome(str, Enum):
    UNCHANGED = 'unchanged'
    RENAMED = 'renamed'
    REPLACED = 'replaced'
    ADDED = 'added'
    REMOVED = 'removed'
    AMBIGUOUS = 'ambiguous'


@dataclass(frozen=True)
class ImportedFile:
    label: str
    digest: ContentDigest


@dataclass(frozen=True)
class ReconcileItem:
    outcome: Outcome
    previous: ImportedFile | None
    incoming: ImportedFile | None
    matched_by_digest: bool | None = None      # True when paired by digest; None when nothing was paired
    label_only_candidate: bool = False         # same label, different bytes: a proposal, never an association


@dataclass(frozen=True)
class Reconciliation:
    items: tuple[ReconcileItem, ...]

    @property
    def needs_explicit_resolution(self) -> bool:
        return any(i.outcome is not Outcome.UNCHANGED for i in self.items)


def reconcile(previous, incoming) -> Reconciliation:
    """Logical outcome of re-importing a stick. Associations are made by content digest only; a filename
    never establishes identity. Only an exactly unchanged stick re-attaches without explicit resolution."""
    prev, inc = list(previous), list(incoming)
    items: list[ReconcileItem] = []
    for p in list(prev):                                 # exact (label, digest) pairs
        match = next((i for i in inc if i == p), None)
        if match is not None:
            prev.remove(p)
            inc.remove(match)
            items.append(ReconcileItem(Outcome.UNCHANGED, p, match, True))
    digests = {x.digest for x in prev} | {x.digest for x in inc}
    for dg in sorted(digests, key=lambda d: (d.algorithm, d.value)):
        ps = [x for x in prev if x.digest == dg]
        ins = [x for x in inc if x.digest == dg]
        if not ps or not ins:
            continue
        if len(ps) == 1 and len(ins) == 1:
            items.append(ReconcileItem(Outcome.RENAMED, ps[0], ins[0], True))
            prev.remove(ps[0]); inc.remove(ins[0])
        else:                                            # same bytes several times: pairing would be a guess
            for x in ps:
                items.append(ReconcileItem(Outcome.AMBIGUOUS, x, None))
                prev.remove(x)
            for x in ins:
                items.append(ReconcileItem(Outcome.AMBIGUOUS, None, x))
                inc.remove(x)
    for p in list(prev):                                 # same label, different bytes
        match = next((i for i in inc if i.label == p.label), None)
        if match is not None:
            items.append(ReconcileItem(Outcome.REPLACED, p, match, None, True))
            prev.remove(p); inc.remove(match)
    items += [ReconcileItem(Outcome.REMOVED, p, None) for p in prev]
    items += [ReconcileItem(Outcome.ADDED, None, i) for i in inc]
    return Reconciliation(tuple(items))
