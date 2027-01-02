"""Assemble the first-boot NGPUADD2 runtime in a fresh Actions workspace."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import shutil
import struct
import subprocess
import sys
import zlib

DEVICE = Path(__file__).resolve().parents[2]
STAGE = Path('runtime')
CORE = Path('UniXNU/scripts')
V2 = 'NativeAdrenoMetalV2.bundle'
PREFIX = '/private/var/ngpu'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def output(*args):
    return subprocess.check_output(args, text=True)


def signature(path):
    details = output('ldid', '-h', path)
    return {key: re.search('^' + key + '=(.+)$', details, re.M)[1]
            for key in ('Identifier', 'CDHash')}


def pack(root):
    entries, body = [], bytearray()
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError(f'unexpected link: {path}')
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix()
        data = path.read_bytes()
        if not data or len(name.encode()) >= 160:
            raise ValueError(name)
        mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
        entry = dict(path=name, mode=mode, bytes=len(data), sha256=digest(data))
        if data[:4] == b'\xcf\xfa\xed\xfe':
            if struct.unpack_from('<I', data, 4)[0] != 0x100000c:
                raise ValueError(f'not ARM64: {name}')
            entry.update(signature(path))
        entries.append(entry)
        encoded = name.encode() + b'\0'
        compressed = zlib.compress(data, 6)
        body.extend(struct.pack('<IIQQ', len(encoded), mode, len(data), len(compressed)))
        for chunk in (encoded, compressed):
            body.extend(chunk)
            body.extend(bytes(-len(chunk) % 8))
    blob = struct.pack('<8sIIQ', b'NGPUADD2', len(entries), 0, 24 + len(body)) + body
    describe = runpy.run_path(str(DEVICE / 'scripts/build-gpu-addon-blob.py'))['describe']
    _, decoded = describe(blob)
    if decoded != [{k: e[k] for k in ('path', 'mode', 'bytes', 'sha256')} for e in entries]:
        raise ValueError('NGPUADD2 round trip failed')
    return blob, entries


def compile_tool(source, dest, identifier, *flags):
    dest.parent.mkdir(exist_ok=True)
    subprocess.run([os.environ['NATIVEMETAL_CLANG'], '--ld-path=' + os.environ['DARWIN_LD'],
                    '-target', 'arm64e-apple-macos27.0', '-isysroot', os.environ['NATIVEMETAL_SDK'],
                    '-Os', '-Wall', '-Werror', *flags, CORE / source, '-o', dest], check=True)
    subprocess.run(['ldid', '-S', '-Iorg.unixnu.' + identifier, dest], check=True)


def bluetooth(temp):
    sys.path.insert(0, str(DEVICE / 'drivers/QcaBluetooth/tools'))
    import native_macos27 as native
    from native_ios27 import _inspect

    original = temp / 'bluetoothd.arm64e'
    subprocess.run(['llvm-lipo', temp / 'bluetoothd', '-thin', 'arm64e', '-output', original], check=True)
    image = native.NativeImage(original)
    identity = signature(original)['Identifier']
    ent = temp / 'bt.plist'
    ent.write_bytes(subprocess.check_output(['ldid', '-e', original]))
    daemon = STAGE / 'sbin/bluetoothd'
    daemon.parent.mkdir()
    daemon.write_bytes(image.vendor_routing().volatile_root_keys().h4_shutdown().capability_adapter().data)
    subprocess.run(['ldid', '-I' + identity, '-S' + str(ent), daemon], check=True)
    daemon.chmod(0o755)
    final = _inspect.Image(daemon)
    if (final.uuid != native.ORIGINAL_UUID or final.subtype != 0x80000002 or
            final.data.count(native.NATIVE_DYLIB + b'\0') != 1 or signature(daemon)['Identifier'] != identity or
            plistlib.loads(subprocess.check_output(['ldid', '-e', daemon])) != plistlib.loads(ent.read_bytes())):
        raise ValueError('Bluetooth runtime identity mismatch')
    (STAGE / 'lib').mkdir()
    files = {}
    for target in ('sbin/BlueTool', 'lib/QcaBTType0.dylib', 'sbin/bluetoothd'):
        p = STAGE / target
        if p != daemon:
            shutil.copy(Path('bt') / p.name, p)
        files[target.replace('sbin/', 'bin/')] = digest(p.read_bytes())
    marker = dict(native_input_sha256=native.ORIGINAL_SHA256, files=files)
    (STAGE / 'sbin/QcaBluetooth.runtime').write_text(json.dumps(marker, sort_keys=True) + '\n')
    shutil.copytree(temp / 'bt-firmware/firmware', STAGE / 'firmware')


def userland(root):
    items = json.loads((DEVICE / 'ota-changelog.json').read_text())['userland_updates']
    required = {'rotation-bin', 'rotation-plist', 'sep-sync-bin', 'sep-sync-plist',
                'dynamic-island-setup', 'dynamic-island-bind-mount', 'dynamic-island-plist'}
    assets = {x['id']: x for x in items}
    jobs = root / 'Library/LaunchDaemons'
    jobs.mkdir(parents=True)
    script = ['#!/bin/sh', 'set -eu', 'PATH=/usr/bin:/bin:/usr/sbin:/sbin',
              'state=/private/var/db/uke-first-install-v1', 'test ! -f "$state" || exit 0',
              'umask 022']
    missing = []
    registry = json.loads((DEVICE / 'userland-components.json').read_text())['components']
    vulkan = next(c for c in registry if c['id'] == 'turnip-vulkan')
    by_path = {item['install_path']: item['id'] for item in items}
    vulkan_ids = {by_path[path] for path in vulkan['files'] if path in by_path}
    if len(vulkan_ids) != len(vulkan['files']):
        missing.append('turnip-vulkan (incomplete local ICD and WSI payload)')
        vulkan_ids.clear()
    for group in (required, {'gunyah-linux', 'gunyah-vmm'}, vulkan_ids):
        valid = {}
        for key in sorted(group):
            if key in assets and '/main/' in assets[key]['url']:
                item = assets[key]
                src = DEVICE / item['url'].split('/main/', 1)[-1]
                if src.is_file() and digest(src.read_bytes()) == item['sha256']:
                    valid[key] = src
        if valid.keys() != group:
            if group == required:
                raise ValueError(f'missing or corrupt: {group - valid.keys()}')
            missing.append('turnip-vulkan' if group == vulkan_ids else 'gunyah')
            continue
        for key, src in valid.items():
            target = assets[key]['install_path']
            if not re.fullmatch(r'/(usr/local/bin|usr/local/lib|usr/local/share/vulkan/icd.d|Library/LaunchDaemons|private/var/ngpu/npu/bin)/[\w.-]+', target):
                raise ValueError(target)
            if target.endswith('.plist'):
                if plistlib.loads(src.read_bytes())['Label'] != Path(target).stem:
                    raise ValueError(target)
            dest = root / 'first-install' / key
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(src, dest)
            dest.chmod(int(assets[key]['mode'], 8))
            script += [f'mkdir -p {Path(target).parent}',
                       f'install -m {dest.stat().st_mode & 0o777:o} {PREFIX}/first-install/{key} {target}',
                       f'cmp {PREFIX}/first-install/{key} {target}']
    for key in sorted(required):
        target = Path(assets[key]['install_path'])
        if target.suffix == '.plist':
            script += [f'launchctl print system/{target.stem} >/dev/null || launchctl bootstrap system {target}',
                       f'launchctl print system/{target.stem} >/dev/null']
    script.append('touch "$state"')
    (root / 'first-install/install.sh').write_text('\n'.join(script) + '\n')
    label = 'org.unixnu.first-install'
    job = dict(Label=label, RunAtLoad=True, ProgramArguments=['/bin/sh', PREFIX + '/first-install/install.sh'],
               StandardErrorPath='/var/log/uke-first-install.log', StartInterval=300)
    (jobs / (label + '.plist')).write_bytes(plistlib.dumps(job))
    return missing


def main():
    STAGE.mkdir()
    gpu = STAGE / 'GPUBundles'
    shutil.copytree(Path('out-nmv2') / V2, gpu / V2)
    plistlib.loads((gpu / V2 / 'Contents/Info.plist').read_bytes())
    signature(gpu / V2 / 'Contents/MacOS/NativeAdrenoMetalV2')
    for name in ('NativeAdrenoMetal', 'NativeAdrenoMetalV2'):
        (gpu / (name + '.publish')).write_text('1\n')
    compile_tool('macos-boot-shims/apfs_boot_util.c', STAGE / 'bootshim/apfs_boot_util', 'apfs_boot_util')
    compile_tool('absent-service/absentd.c', STAGE / 'bin/unixnu-absentd', 'absentd',
                 '-fblocks', '-framework', 'CoreFoundation')
    bluetooth(Path(os.environ['RUNNER_TEMP']))
    template = STAGE / 'Library/User Template/Non_localized'
    template.mkdir(parents=True)
    (template / '.skipbuddy').write_bytes(b'\n')
    missing = userland(STAGE)
    for component in missing:
        print('::warning::Optional component omitted: ' + component)
    blob, entries = pack(STAGE)
    out = Path('private')
    out.mkdir()
    (out / 'gpuaddon.bin').write_bytes(blob)
    manifest = dict(pair=os.environ['PAIR'], device=os.environ['GITHUB_SHA'], sha256=digest(blob),
                    core=output('git', '-C', 'UniXNU', 'rev-parse', 'HEAD').strip(),
                    metal=output('git', '-C', 'NativeMetal', 'rev-parse', 'HEAD').strip(),
                    files=entries, optional_missing=missing, hardware_verified=False)
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
        print(f'NGPUADD2: {len(entries)} entries. Hardware unverified. Optional omissions: {missing}', file=summary)


if __name__ == '__main__':
    main()
