#!/usr/bin/python3
"""Read-only diagnostic: what do the storage domains see right now? (ADR 0044)

    sudo -u cue ./check_creative_storage.py [--config /etc/cue/storage.yaml] [--performance-path /var/lib/cue]

It loads the optional storage settings, runs ONE collector pass (identity and capacity of the creative filesystem taken from one open
directory, `cue.storage_host.HostProbes`) and prints the per-domain summary as JSON. It writes nothing, installs nothing, changes no
service and is not used by Cue Core. The creative directory is 0750 cue:cue, so run it as the service user. It must be run with
`cue` importable (a checkout, or the staged copy); it does not touch /opt/cue.
"""
import argparse
import json
import sys

from cue import storage_host as H
from cue.storage import domains as D
from cue.storage import policy as P

DEFAULT_PERFORMANCE_RESERVE = 16106127360     # the existing cache.min_free_bytes default (15 GiB)


def collect(config, performance_path, reserve=DEFAULT_PERFORMANCE_RESERVE, probes=None):
    spec = H.load(config)
    d = D.StorageDomains(performance_path, P.Policy.build(reserve), probes or H.HostProbes(), spec)
    d.refresh()
    out = {'configured': spec is not None, 'domains': d.summary()}
    st = d.state(D.CREATIVE)
    out['creative_state'] = {'state': st.state, 'reason': st.reason, 'generation': st.generation}
    return out


def main(argv=None, probes=None, out=print):
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--config', default=H.DEFAULT_PATH)
    p.add_argument('--performance-path', default='/var/lib/cue')
    p.add_argument('--performance-reserve-bytes', type=int, default=DEFAULT_PERFORMANCE_RESERVE)
    a = p.parse_args(argv)
    try:
        out(json.dumps(collect(a.config, a.performance_path, a.performance_reserve_bytes, probes), indent=2, sort_keys=True))
    except H.StorageSettingsError as e:
        out('INVALID storage settings: ' + '; '.join(e.problems))
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
