# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deploy only this Compose project, recording isolation and health evidence."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import time
from urllib.request import urlopen

SOURCE = Path('/home/jason/projects/nexent-test-dashboard')
RUNTIME = Path('/home/jason/nexent-test-dashboard')


def command(argv):
    return subprocess.run(argv, cwd=SOURCE, capture_output=True, text=True, check=True)


def product_inventory():
    names = command(['docker', 'ps', '--format', '{{.Names}}']).stdout.splitlines()
    names = [n for n in names if n.startswith('nexent-') and not n.startswith('nexent-test-dashboard-')]
    if not names:
        return {}
    data = json.loads(command(['docker', 'inspect', *names]).stdout)
    return {r['Name'].lstrip('/'): {'id': r['Id'], 'started_at': r['State']['StartedAt']} for r in data}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', default='source-v1-release.tar.gz')
    args = parser.parse_args()
    if Path(args.archive).name != args.archive:
        raise ValueError('Expected a backup archive basename')
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup = RUNTIME / 'backups' / ('deployment-' + stamp)
    backup.mkdir(mode=0o700)
    for name in ['compose.yaml', '.env']:
        (backup / name).write_bytes((SOURCE / name).read_bytes())
        (backup / name).chmod(0o600)
    before = product_inventory()
    (backup / 'product-before.json').write_text(json.dumps(before, indent=2))
    compose = ['docker', 'compose', '-p', 'nexent-test-dashboard']
    data = json.loads(command([*compose, 'config', '--format', 'json']).stdout)
    assert set(data['services']) == {'collector', 'web'}
    for service in data['services'].values():
        assert service['user'] == '1000:1000' and service['read_only'] is True
        assert service['cap_drop'] == ['ALL']
        assert service['tmpfs'] == ['/tmp:size=16m,mode=1777']
        assert 'docker.sock' not in json.dumps(service)
        for volume in service.get('volumes', []):
            if volume['source'].startswith('/home/jason/nexent-test-suite/'):
                assert volume['read_only'] is True
                assert Path(volume['source']).is_dir()
    assert data['services']['collector']['network_mode'] == 'none'
    assert data['services']['web']['ports'][0]['host_ip'] == '127.0.0.1'
    existing = command([*compose, 'ps', '-q', 'web']).stdout.split()
    if existing:
        web = json.loads(command(['docker', 'inspect', existing[0]]).stdout)[0]
        assert web['Config']['Labels']['com.docker.compose.project'] == 'nexent-test-dashboard'
        bindings = web['HostConfig']['PortBindings']['8080/tcp']
        assert bindings == [{'HostIp': '127.0.0.1', 'HostPort': '18130'}]
    else:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 18130))
    receipt = {'phase': 'CONFIG_VERIFIED', 'backup': str(backup), 'product_before': before,
               'source_archive_sha256': hashlib.sha256((RUNTIME / 'backups' / args.archive).read_bytes()).hexdigest()}
    (backup / 'receipt.json').write_text(json.dumps(receipt, indent=2))
    try:
        up = command([*compose, 'up', '-d', '--no-build', '--pull', 'never'])
        (backup / 'up.log').write_text(up.stdout + up.stderr)
        deadline = time.monotonic() + 30
        while True:
            try:
                with urlopen('http://127.0.0.1:18130/data/index.json', timeout=3) as response:
                    index = json.load(response)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)
        ids = command([*compose, 'ps', '-q']).stdout.split()
        inspected = json.loads(command(['docker', 'inspect', *ids]).stdout)
        safe_inventory = []
        for container in inspected:
            assert container['HostConfig']['ReadonlyRootfs'] is True
            assert container['Config']['User'] == '1000:1000'
            if container['Config']['Labels']['com.docker.compose.service'] == 'collector':
                assert container['HostConfig']['NetworkMode'] == 'none'
            safe_inventory.append({'name': container['Name'], 'image': container['Image'],
                'readonly_root': container['HostConfig']['ReadonlyRootfs'],
                'network': container['HostConfig']['NetworkMode'],
                'mounts': [{'source': m['Source'], 'destination': m['Destination'], 'rw': m['RW']} for m in container['Mounts']]})
        after = product_inventory()
        receipt.update(phase='DEPLOYED', containers=safe_inventory, product_after=after,
            product_containers_unchanged=before == after, batches=len(index['batches']),
            data_collected_at=index['generated_at'], latest_daily=index['latest_daily'])
        (backup / 'receipt.json').write_text(json.dumps(receipt, indent=2))
        print(json.dumps({'phase': 'DEPLOYED', 'receipt': str(backup / 'receipt.json'),
                          'batches': len(index['batches']), 'product_containers_unchanged': before == after}))
    except Exception as exc:
        receipt['phase'] = 'DEPLOY_FAILED'
        if isinstance(exc, subprocess.CalledProcessError):
            (backup / 'failed-command.log').write_text((exc.stdout or '') + (exc.stderr or ''))
        (backup / 'receipt.json').write_text(json.dumps(receipt, indent=2))
        raise


if __name__ == '__main__':
    main()
