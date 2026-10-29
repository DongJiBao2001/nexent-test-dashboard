# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Extract only CPython/stdlib/ELF libraries from an immutable local image."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile

EXTRACT = r'''
import os,pathlib,re,subprocess,sys,tarfile
base=pathlib.Path('/usr/local/lib/python3.11')
binary=pathlib.Path('/usr/local/bin/python3.11')
assert sys.version_info[:2]==(3,11) and base.is_dir() and binary.is_file()
dependencies=set()
for executable in [binary,*sorted((base/'lib-dynload').glob('*.so'))]:
    if executable.name.startswith('_tkinter.'):continue
    r=subprocess.run(['ldd',str(executable)],capture_output=True,text=True,timeout=10)
    assert 'not found' not in r.stdout, 'Missing ELF dependency'
    dependencies.update(token for line in r.stdout.splitlines() for token in line.split()
                        if token.startswith('/') and pathlib.Path(token).is_file())
def keep(member):
    parts=pathlib.PurePosixPath(member.name).parts
    if any(p in {'site-packages','__pycache__','test','tests','ensurepip','idlelib','turtledemo'} for p in parts):return None
    if pathlib.PurePosixPath(member.name).name.startswith('_tkinter.'):return None
    member.uid=member.gid=0;member.uname=member.gname='';return member
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as out:
    out.add(base,arcname='usr/local/lib/python3.11',filter=keep)
    for alias in ['python','python3','python3.11']:
        out.add(binary,arcname='usr/local/bin/'+alias,recursive=False,filter=keep)
    for path in sorted(dependencies):
        path=os.path.normpath(path)
        assert path.startswith(('/lib/','/lib64/','/usr/lib/','/usr/local/lib/'))
        out.add(path,arcname=path.lstrip('/'),recursive=False,filter=keep)
    for name,mode in [('etc',0o755),('tmp',0o1777)]:
        entry=tarfile.TarInfo(name);entry.type=tarfile.DIRTYPE;entry.mode=mode;out.addfile(entry)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', required=True)
    parser.add_argument('--output', type=Path, default=Path('.runtime/python-rootfs.tar.gz'))
    args = parser.parse_args()
    inspect = json.loads(subprocess.run(['docker', 'image', 'inspect', args.image], check=True, capture_output=True).stdout)[0]
    pinned = inspect['Id']
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise RuntimeError('Runtime archive exists; verify it instead of silently replacing it')
    with args.output.open('wb') as output:
        run = subprocess.run(['docker', 'run', '--rm', '--network', 'none', '--read-only',
            '--workdir', '/tmp', '--env', 'PYTHONPATH=', '--entrypoint', '/usr/local/bin/python3.11',
            pinned, '-I', '-c', EXTRACT], stdout=output, stderr=subprocess.PIPE)
    if run.returncode:
        raise RuntimeError('Runtime extraction failed; retain archive for diagnosis')
    names = []
    with tarfile.open(args.output) as archive:
        for member in archive:
            name = member.name
            if '..' in Path(name).parts or not name.startswith(('usr/local/', 'lib/', 'lib64/', 'usr/lib/', 'etc', 'tmp')):
                raise RuntimeError('Unexpected rootfs member')
            if any(p in Path(name).parts for p in ['site-packages', 'ssh-keys', 'backend', 'node_modules']):
                raise RuntimeError('Unexpected application or credential material')
            names.append(name)
    receipt = {'source_image_id': pinned, 'python': '3.11', 'members': len(names),
               'size': args.output.stat().st_size, 'sha256': hashlib.sha256(args.output.read_bytes()).hexdigest(),
               'application_code_included': False, 'product_environment_included': False}
    args.output.with_suffix('.receipt.json').write_text(json.dumps(receipt, indent=2))
    print(json.dumps(receipt))


if __name__ == '__main__':
    main()
