"""Actual Linux flock/symlink/FIFO guards on isolated transport fixtures."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    image = json.loads((ROOT / 'docs/evidence/phase-7-direct-runner-import.json').read_bytes())['cluster_reference']
    code = r'''
import fcntl,io,json,os,runpy,shutil,tempfile
from pathlib import Path
module=runpy.run_path('/workspace/scripts/session_archive_stream.py')
send=module['send']; cases=[]
with tempfile.TemporaryDirectory() as temp:
 for case in ('exclusive-lock','symlink','fifo','missing-lock','file-count'):
  root=Path(temp)/case
  shutil.copytree('/workspace/docs/evidence/phase-7-direct-hybrid-initial-failure',root)
  (root/'export-manifest.json').unlink()
  lock=None
  if case=='exclusive-lock':
   lock=(root/'operations.jsonl.lock').open('rb')
   fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
  elif case=='symlink': os.symlink('/etc/passwd',root/'forbidden-link')
  elif case=='fifo': os.mkfifo(root/'forbidden-fifo')
  elif case=='missing-lock': (root/'operations.jsonl.lock').unlink()
  try:
   send(root,io.BytesIO(),'transport-test',1024**2,4 if case=='file-count' else 100)
  except (ValueError,BlockingIOError,FileNotFoundError) as error:
   cases.append({'case':case,'rejected':True,'error_type':type(error).__name__,'error':str(error)})
  else: raise AssertionError('Unsafe Linux sender accepted '+case)
  finally:
   if lock is not None: lock.close()
print(json.dumps({'status':'PASS','cases':cases,'scope':'Isolated real Linux transport fixtures, not JVM measurements'}))
'''
    result = subprocess.run(['docker', 'run', '--rm', '--network', 'none', '--read-only', '--user', '10001:10001',
        '--memory', '128m', '--tmpfs', '/tmp:rw,size=8m', '--mount',
        'type=bind,source=' + str(ROOT) + ',target=/workspace,readonly', '--entrypoint', 'python', image, '-c', code],
        capture_output=True, text=True, encoding='utf-8', timeout=45)
    if result.returncode:
        raise RuntimeError('Linux transport guard failure: ' + result.stderr[-2000:])
    report = json.loads(result.stdout)
    assert report['status'] == 'PASS' and len(report['cases']) == 5
    (ROOT / 'docs/evidence/phase-7-stream-linux-guards.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('PASS actual Linux exclusive flock, symlink, FIFO, missing lock and file-count guards')


if __name__ == '__main__':
    main()
