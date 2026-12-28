"""Rig for the V4.3 lifecycle tests: a REAL durable store on a temporary filesystem, REAL archive files in a directory that
stands in for a mounted prepared backup medium, a FAKE media system (nothing here can touch a device) and the service."""
import os
import shutil
import tempfile

from cue.backup.service import BackupService
from cue.media.prepare import MediaManager
from cue.media.system import FakeMediaSystem
from tests import mediarig
from tests.storerig import Rig as StoreRig
from tests.storerig import _with_song, add_songs_and_setlist, one_cue_song


class Lifecycle:
    def __init__(self, reserve=0, fault=None, free=None, with_media=True, store_rig=None, media_dir=None):
        self.r = store_rig or StoreRig(reserve=reserve)
        self.tmp = tempfile.mkdtemp(prefix='cue-life-')
        self.media_dir = media_dir or os.path.join(self.tmp, 'medium')
        os.makedirs(self.media_dir, exist_ok=True)
        self.system = FakeMediaSystem()
        self.dev = mediarig.prepared('sdb', 'B1', root=self.media_dir)
        if free is not None:
            from dataclasses import replace
            self.dev = replace(self.dev, free_bytes=free)
        if with_media:
            self.system.add(self.dev)
        self.manager = MediaManager(self.system, None, import_identities=lambda: set())
        self.idle_flag = [True]
        self.service = BackupService(self.r.store, self.r.shared, self.manager, idle=lambda: self.idle_flag[0],
                                     clock=lambda: ('2026-12-27T10:00:00Z', 'reliable'), chunk_size=1000,
                                     fault=fault or (lambda n: None), synchronous=True)

    @property
    def media_id(self):
        return self.manager.scan()[0].media_id

    def seed(self, n=3, setlist=True, publish=True):
        """n retained and published songs (a setlist of them when asked, and an immutable published build of that setlist:
        a performance backup is of a build)."""
        srcs = [self.r.source(i) for i in range(1, n + 1)]
        if setlist:
            edit = add_songs_and_setlist([(f's{i}', f'Song {i}', i - 1) for i in range(1, n + 1)])
        else:
            def edit(lib, new):
                for k, a in enumerate(new):
                    lib = _with_song(lib, one_cue_song(f's{k + 1}', f'Song {k + 1}', a.asset_id))
                return lib
        self.r.store.commit_library(sources=srcs, edit=edit)
        if setlist and publish:
            self.build_id = self.r.store.publish_build('show')

    def backup(self, profile='performance', **sel):
        sel = sel or {'setlist_id': 'show'}
        plan = self.service.plan_backup(profile, self.media_id, **sel)
        self.service.start_backup(plan['plan'], profile, self.media_id, **sel)
        return plan, self.service.status()['transaction']

    def restart(self):
        """Restart the durable store (a new process in effect) and rebind the service to it."""
        store = self.r.reopen()
        self.service.store = store
        return store

    def archives(self):
        return sorted(n for n in os.listdir(self.media_dir) if not n.startswith('.'))

    def cleanup(self):
        self.r.cleanup()
        shutil.rmtree(self.tmp, ignore_errors=True)
