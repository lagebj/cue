"""PR 39 third remediation negative controls (F09, F10) through the production path. Run with the repository root as argument against dac5b3c
(the reviewed behaviour) and against the corrected tree:  python3 tests/prototypes/pr39_third_negative_controls.py <repository root>"""
import sys

root = sys.argv[1]
sys.path.insert(0, root)
from dataclasses import replace  # noqa: E402

from tests.test_t5_remediation_capabilities import Base, RESERVED  # noqa: E402
from tests.test_t5_remediation_associations import Base as AssocBase  # noqa: E402


class F09(Base):
    def runTest(self):
        self.solo()
        old = self.t.publish()
        self.opaque('alpha-only', ('future_cap',), RESERVED)
        orig = self.st.published_build(old)
        name, _ = self.a.export('performance', setlist_id='both', build_id=old)
        d = self.a.dest()
        self.a.restore(d, name)
        (b,) = d.r.store.snapshot().builds
        got = d.r.store.published_build(b.build_id)
        print('F09 original build required/reserved:', tuple(orig.required), dict(orig.reserved), '| restored from the Performance archive:',
              tuple(got.required), dict(got.reserved), '| archive format', self.a.manifest(name)['format'])


class F10(AssocBase):
    def runTest(self):
        c1, c2 = self.cues()
        self.draft([c1, replace(c2, layers=tuple(replace(l, bus='B') for l in c2.layers))])
        self.t.add_candidate(8, song='alpha')
        self.draft(self.cues())
        st = self.state()
        try:
            self.full('alpha', 'beta')
            cov = self.a.coverage('alpha')
            print('F10 association', st['state'], 'structure_not_retained', st['structure_not_retained'], '| Full backup made; coverage',
                  cov['state'], 'covers_editing', cov['covers_editing'], '| description retained:', len(self.ts_ctx()) == 3 and self.ts_ctx()[2] is not None)
        except Exception as e:
            print('F10 association', st['state'], '| Full backup refused:', type(e).__name__)

    def ts_ctx(self):
        return self.st.catalog.timing.song('alpha').context['p2']


for case in (F09, F10):
    t = case()
    t.setUp()
    try:
        t.runTest()
    finally:
        t.doCleanups()
