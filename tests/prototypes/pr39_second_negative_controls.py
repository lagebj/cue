"""PR 39 second remediation negative controls (F06, F07, F08) through the production path. Not a test: run
`python3 tests/prototypes/pr39_second_negative_controls.py <repository root>` against 63dab9c (the reviewed behaviour) and against the corrected tree."""
import os
import shutil
import sys
import tempfile

root = sys.argv[1]
sys.path.insert(0, root)
from tests.test_t5_remediation_capabilities import Base, RESERVED  # noqa: E402
from tests import v43rig as V  # noqa: E402
from tests.backuprig import Lifecycle  # noqa: E402


class T(Base):
    def runTest(self):
        a = self.a
        b1 = self.t.publish()
        a.export('full', setlist_id='both', build_id=b1)
        before = a.coverage('alpha')['state']
        self.solo()
        self.opaque('alpha-only', ('future_cap',), RESERVED)
        print('F06 before the further build:', before, '| after a build adds future_cap + reserved metadata:', a.coverage('alpha')['state'])
        old = self.st.published_build(b1)
        name, _ = a.export('full', setlist_id='both', build_id=b1)
        d = a.dest()
        a.restore(d, name)
        (b,) = d.r.store.snapshot().builds
        got = d.r.store.published_build(b.build_id)
        print('F07 historical build required/reserved:', tuple(old.required), dict(old.reserved), '| restored:', tuple(got.required), dict(got.reserved))


t = T()
t.setUp()
try:
    t.runTest()
finally:
    t.a.cleanup()

life = Lifecycle()
life.seed(3)
life.backup('performance')
tmp = tempfile.mkdtemp()
shutil.copytree(life.r.root, os.path.join(tmp, 'library'))
out = V.frozen({'op': 'probe_store', 'root': os.path.join(tmp, 'library')})
print('F08 frozen V4.3 reader on a freshly written format 1 store:', out['state'], out['problems'])
life.cleanup()
shutil.rmtree(tmp, ignore_errors=True)
