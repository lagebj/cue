#!/usr/bin/env python3
"""SIMULATED mpv for tests: speaks just enough JSON IPC, plays 'forever' until told to quit.
Records its argv (one line) to $CUE_FAKE_ARGV."""
import json, os, socket, sys

sock_path = next(a.split('=', 1)[1] for a in sys.argv if a.startswith('--input-ipc-server='))
with open(os.environ['CUE_FAKE_ARGV'], 'a') as f:
    f.write(' '.join(sys.argv[1:]) + '\n')
srv = socket.socket(socket.AF_UNIX)
srv.bind(sock_path)
srv.listen(1)
conn, _ = srv.accept()
buf = b''
while True:
    data = conn.recv(4096)
    if not data:
        break
    buf += data
    while b'\n' in buf:
        line, buf = buf.split(b'\n', 1)
        msg = json.loads(line)
        cmd = msg.get('command', [])
        if cmd and cmd[0] == 'quit':
            sys.exit(0)
        if cmd and cmd[0] == 'loadfile':
            for m in ({'request_id': msg.get('request_id'), 'error': 'success'}, {'event': 'playback-restart'},
                      {'event': 'property-change', 'name': 'current-ao', 'data': 'alsa'}):
                conn.sendall(json.dumps(m).encode() + b'\n')
