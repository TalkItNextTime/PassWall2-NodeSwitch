#!/usr/bin/env python3
"""Build the OpenWrt opkg tar-format package from the current directory."""
import gzip
import io
import json
from pathlib import Path, PurePosixPath
import tarfile


NAME = 'luci-app-nodeswitch'
VERSION = '1.1.0-r1'
OUTPUT = f'{NAME}_{VERSION}_all.ipk'
FILES = {
    'view.js': ('www/luci-static/resources/view/nodeswitch.js', 0o644),
    'style.css': ('www/luci-static/resources/nodeswitch/style.css', 0o644),
    'backend.py': ('usr/libexec/rpcd/nodeswitch', 0o755),
    'nodeswitch.py': ('usr/share/nodeswitch/nodeswitch.py', 0o755),
}
MENU = {'admin/services/nodeswitch': {
    'title': 'NodeSwitch', 'order': 70,
    'action': {'type': 'view', 'path': 'nodeswitch'},
    'depends': {'acl': [NAME]},
}}
ACL = {NAME: {
    'description': 'View NodeSwitch status and manage proxy selection',
    'read': {'ubus': {'nodeswitch': ['status']}},
    'write': {'ubus': {'nodeswitch': ['action']}},
}}
REFRESH = b'''#!/bin/sh
[ -z "$IPKG_INSTROOT" ] || exit 0
rm -f /tmp/luci-indexcache /tmp/luci-indexcache.* /tmp/luci-modulecache/*
/etc/init.d/rpcd reload || /etc/init.d/rpcd restart
'''


def archive(files):
    """Return a gzip-compressed USTAR, with explicit root-owned parent dirs."""
    buf = io.BytesIO()
    dirs = set()
    with tarfile.open(fileobj=buf, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        for path, (content, mode) in files.items():
            for parent in reversed(PurePosixPath(path).parents):
                if str(parent) == '.' or parent in dirs:
                    continue
                entry = tarfile.TarInfo('./' + str(parent))
                entry.type = tarfile.DIRTYPE
                entry.mode = 0o755
                tar.addfile(entry)
                dirs.add(parent)
            entry = tarfile.TarInfo('./' + path)
            entry.mode = mode
            entry.size = len(content)
            tar.addfile(entry, io.BytesIO(content))
    return gzip.compress(buf.getvalue(), mtime=0)


def build():
    data = {}
    for source, (target, mode) in FILES.items():
        text = Path(source).read_text(encoding='utf-8-sig')
        if not text.strip():
            raise ValueError(f'{source} 为空')
        if source.endswith('.py'):
            if not text.startswith('#!'):
                text = '#!/usr/bin/python3\n' + text
            compile(text, source, 'exec')
        data[target] = (text.encode('utf-8'), mode)
    for folder, metadata in [('luci/menu.d', MENU), ('rpcd/acl.d', ACL)]:
        data[f'usr/share/{folder}/{NAME}.json'] = (
            (json.dumps(metadata, indent=2) + '\n').encode(), 0o644)

    size = sum(len(content) for content, mode in data.values())
    control = f'''Package: {NAME}
Version: {VERSION}
Architecture: all
Depends: luci-base, rpcd
Section: luci
Maintainer: NodeSwitch
Installed-Size: {size}
Description: LuCI frontend for NodeSwitch on PassWall2 (requires Python 3)
'''
    meta = {'control': (control.encode(), 0o644),
            'postinst': (REFRESH, 0o755), 'postrm': (REFRESH, 0o755)}
    return archive({'debian-binary': (b'2.0\n', 0o644),
                    'control.tar.gz': (archive(meta), 0o644),
                    'data.tar.gz': (archive(data), 0o644)})


if __name__ == '__main__':
    try:
        package = build()
    except (OSError, ValueError, SyntaxError) as error:
        raise SystemExit(f'打包失败：{error}')
    Path(OUTPUT).write_bytes(package)
    print(f'{OUTPUT} ({len(package)} bytes)')
