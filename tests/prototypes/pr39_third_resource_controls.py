"""PR 39 third remediation negative controls for F11 and F12 (creative resource lifecycle and storage admission). Run with the repository root as the
argument against dac5b3c (the reviewed behaviour) and against the corrected tree. Synthetic catalogue; nothing is fetched or installed."""
import os
import sys
import tempfile

root = sys.argv[1]
sys.path.insert(0, root)
from cue.resources import manager as M  # noqa: E402
from tests.test_resources_manager import catalogue, package  # noqa: E402

GiB = 1 << 30
A1, C1, A2, C2 = 'a1' * 32, 'c1' * 32, 'a2' * 32, 'c2' * 32
cat = catalogue(package('fx.one', ('a',)))
new = hasattr(M, 'Artifact')

if new:
    from tests.resourcerig import Rig
    rig = Rig()
    mgr = M.Manager(cat, rig.domains, supported_adapters=(('fx-engine', '1.0'),))
    ctx = M.Context('MANAGEMENT', idle=True)
    mgr.record_installed('fx.one', version='1', installed_bytes=GiB, archive_sha256=A1, content_sha256=C1, ctx=ctx)
    mgr.record_licence('fx.one', 'permitted', 'reviewed', ctx)
    mgr.record_technical('fx.one.a', 'pass', ('fx-engine', '1.0'), ctx)
    mgr.record_audition('fx.one.a', 'approved', ctx)
    before = mgr.detail('fx.one.a', ctx)['effective_available']
    mgr.record_installed('fx.one', version='2', installed_bytes=GiB, archive_sha256=A2, content_sha256=C2, ctx=ctx)
    d = mgr.detail('fx.one.a', ctx)
    print('F11 qualified v1 available:', before, '| after replacing by v2 (new digests):', d['effective_available'], d['unavailable_reasons'])
    rig.unmount()
    p = mgr.plan_provisioning(['fx.one'], ctx, measured={'fx.one': {'archive': GiB, 'expanded': GiB}})
    entries_before = rig.creative_entries()
    try:
        mgr.set_source_enabled('fx.one.a', False, ctx)
        w = 'mutation allowed'
    except M.ResourceError as e:
        w = 'refused ' + e.code
    print('F12 creative storage unavailable: plan fits =', p['fits'], '| mutation:', w, '| files created on the system path:', rig.creative_entries() != entries_before)
    rig.cleanup()
else:
    tmp = tempfile.mkdtemp()
    mgr = M.Manager(cat, M.Store(os.path.join(tmp, 'state.json')), ceiling=50 * GiB, reserve=10 * GiB, supported_adapters=('fx-engine',))
    ctx = M.Context('MANAGEMENT', idle=True)
    mgr.record_installed('fx.one', version='1', installed_bytes=GiB, archive_sha256=A1, content_sha256=C1, ctx=ctx)
    mgr.record_licence('fx.one', 'permitted', 'reviewed', ctx)
    st = mgr.store.load()
    mgr.store.save(M.State(st.revision + 1, {**st.packages, 'fx.one': M.PackageState(**{**vars(st.package('fx.one')), 'adapter': 'fx-engine'})}, st.sources))
    mgr.record_qualification('fx.one.a', 'qualified', ctx)
    before = mgr.detail('fx.one.a', ctx)['effective_available']
    mgr.record_installed('fx.one', version='2', installed_bytes=GiB, archive_sha256=A2, content_sha256=C2, ctx=ctx)
    d = mgr.detail('fx.one.a', ctx)
    print('F11 qualified v1 available:', before, '| after replacing by v2 (new digests):', d['effective_available'], d['unavailable_reasons'])
    bad = M.Context('MANAGEMENT', idle=True, creative_storage_ok=False)
    p = mgr.plan_provisioning(['fx.one'], bad, measured={'fx.one': {'archive': GiB, 'expanded': GiB}}, free_bytes=None)
    try:
        mgr.set_source_enabled('fx.one.a', False, bad)
        w = 'mutation allowed'
    except M.ResourceError as e:
        w = 'refused ' + e.code
    print('F12 creative storage unavailable: plan fits =', p['fits'], '| mutation:', w, '| state written regardless of storage health')
