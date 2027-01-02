"""Cross-compile the macOS 27 Bluetooth helpers with cctools and ldid."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys

root, out = map(Path, sys.argv[1:])
sys.path.insert(0, str(root / 'tools'))
import native_macos27 as native

out.mkdir(parents=True, exist_ok=True)
target = 'arm64e-apple-macos27.0'
header = out / 'qbt_macos27_layout.h'
header.write_text(native.layout_header())
entitlements = out / 'BlueTool.entitlements.plist'
entitlements.write_bytes(plistlib.dumps({'com.apple.private.security.no-container': True}))
job = out / 'com.apple.BlueTool.plist'
job.write_bytes(plistlib.dumps(dict(
    Label='com.apple.BlueTool', ProgramArguments=['/usr/sbin/BlueTool', '-R'],
    MachServices={'com.apple.BlueTool': True}, UserName='root',
    POSIXSpawnType='Interactive', EnableTransactions=True,
    EnablePressuredExit=False, ThrottleInterval=3)))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(name, source, identifier, flags, report, extra):
    binary = out / name
    command = ['clang', '--ld-path=' + os.environ['DARWIN_LD'], '-target', target,
               '-isysroot', os.environ['NATIVEMETAL_SDK'], '-O2', '-Wall', '-Wextra',
               '-Werror', '-fstack-protector-strong', *flags, str(source), '-o', str(binary)]
    subprocess.run(command, check=True)
    sign = '-S' + str(entitlements) if name == 'BlueTool' else '-S'
    subprocess.run(['ldid', '-I' + identifier, sign, binary], check=True)
    detail = subprocess.check_output(['ldid', '-h', binary], text=True)
    cdhash = re.search(r'^CDHash=([0-9a-f]{40})$', detail, re.M)
    if not cdhash or 'Identifier=' + identifier not in detail:
        raise ValueError(detail)
    inputs = {source.name: digest(source)}
    metadata = {}
    if name == 'BlueTool':
        if plistlib.loads(subprocess.check_output(['ldid', '-e', binary])) != plistlib.loads(entitlements.read_bytes()):
            raise ValueError('BlueTool entitlement mismatch')
    else:
        inputs = {str(p.relative_to(root)): digest(p) for p in (source, root / 'tools/native_macos27.py')}
        metadata.update(native_input_sha256=native.ORIGINAL_SHA256, native_uuid=native.ORIGINAL_UUID)
    metadata.update(built=True, hardware_verified=False, target=target, command=command,
                    cdhash=cdhash[1], inputs=inputs, files={p.name: digest(p) for p in (binary, extra)})
    (out / report).write_text(json.dumps(metadata, indent=2) + '\n')


build('BlueTool', root / 'userland/BlueTool.c', 'org.unixnu.bluetooth.BlueTool',
      ['-fblocks'], 'report.json', job)
build('QcaBTType0.dylib', root / 'userland/Type0.c', 'org.unixnu.bluetooth.Type0',
      ['-dynamiclib', '-install_name', native.NATIVE_DYLIB.decode(), '-fvisibility=hidden',
       '-I', str(out), '-DQBT_LAYOUT_HEADER="' + header.name + '"'], 'type0-report.json', header)
