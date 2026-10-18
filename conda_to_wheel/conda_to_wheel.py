#!/usr/bin/env python3
"""Repackage Conda-hosted Python distributions carrying PEP 427 wheel metadata.

Only *pure Python* wheels are supported here. Native executables belong in an
explicit package adapter, which must provide a platform tag and audit the binary.
"""
from __future__ import annotations

import argparse
import base64
import csv
import email.parser
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

try:
    from compression import zstd as stdlib_zstd  # Python 3.14+
except ImportError:
    stdlib_zstd = None
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import urlopen


class ConversionError(ValueError):
    """Archive cannot safely be converted to a wheel."""


def download_conda_archive(url: str, *, timeout: float = 45) -> Path:
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.path.endswith(('.conda', '.tar.bz2')):
        raise ConversionError('Expected an HTTP(S) URL for a .conda or .tar.bz2 package')
    fd, name = tempfile.mkstemp(prefix='conda-download-', suffix='.conda' if parsed.path.endswith('.conda') else '.tar.bz2')
    output = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream, urlopen(url, timeout=timeout) as response:
            shutil.copyfileobj(response, stream)
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return output


def resolve_conda_package_url(channel: str, package_name: str, *, subdir: str = 'noarch', timeout: float = 45) -> str:
    if not re.fullmatch(r'[A-Za-z0-9_-]+', subdir):
        raise ConversionError(f'Invalid Conda subdir: {subdir!r}')
    parsed = urlparse(channel)
    if parsed.scheme:
        if parsed.scheme not in ('http', 'https'):
            raise ConversionError('Channel must use HTTP(S)')
        base = channel.rstrip('/')
    else:
        base = 'https://conda.anaconda.org/' + quote(channel.strip('/'), safe='/')
    # ``current_repodata.json`` contains the newest builds only.  It is much
    # smaller than the full historical index and matches this resolver's
    # purpose: selecting the latest package.
    try:
        with urlopen(f'{base}/{subdir}/current_repodata.json', timeout=timeout) as response:
            repodata = json.load(response)
    except HTTPError as exc:
        if exc.code != 404:
            raise
        # Some smaller channels publish only the complete historical index.
        exc.close()
        with urlopen(f'{base}/{subdir}/repodata.json', timeout=timeout) as response:
            repodata = json.load(response)
    candidates = [(fn, data) for group in ('packages.conda', 'packages')
                  for fn, data in repodata.get(group, {}).items()
                  if data.get('name', '').casefold() == package_name.casefold()]
    if not candidates:
        raise ConversionError(f'No {package_name!r} in {base}/{subdir}')
    filename, _ = max(candidates, key=lambda row: (row[1].get('timestamp', 0), row[0].endswith('.conda'), row[0]))
    return f'{base}/{subdir}/{quote(filename)}'


def download_conda_package(channel: str, package_name: str, *, subdir: str = 'noarch') -> Path:
    return download_conda_archive(resolve_conda_package_url(channel, package_name, subdir=subdir))


def _safe_member_name(name: str) -> None:
    p = PurePosixPath(name)
    if not name or name.startswith('/') or '\\' in name or '..' in p.parts or '.' == name:
        raise ConversionError(f'Unsafe archive member: {name!r}')


def _extract_tar(tar: tarfile.TarFile, root: Path) -> None:
    # Do not allow symlinks, hardlinks or device entries from arbitrary archives.
    for member in tar.getmembers():
        _safe_member_name(member.name)
        if not (member.isfile() or member.isdir()):
            raise ConversionError(f'Unsafe member type: {member.name}')
    for member in tar.getmembers():
        target = root / member.name
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True)
        elif member.isfile():
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as stream, target.open('wb') as dst:
                shutil.copyfileobj(stream, dst)
            target.chmod(member.mode & 0o777)


def extract_conda(source: Path, destination: Path) -> tuple[Path, dict]:
    """Extract package payload safely; return (payload directory, info/index.json)."""
    destination.mkdir(parents=True, exist_ok=True)
    source = Path(source)
    if source.name.endswith('.tar.bz2'):
        with tarfile.open(source, mode='r:bz2') as tar:
            _extract_tar(tar, destination)
        info = destination / 'info' / 'index.json'
        meta = json.loads(info.read_text()) if info.exists() else {}
        return destination, meta
    if source.suffix != '.conda':
        raise ConversionError(f'Unsupported file type: {source}')
    with zipfile.ZipFile(source) as z:
        payload = [n for n in z.namelist() if n.startswith('pkg-') and n.endswith('.tar.zst')]
        info = [n for n in z.namelist() if n.startswith('info-') and n.endswith('.tar.zst')]
        if len(payload) != 1 or len(info) != 1:
            raise ConversionError('Expected exactly one pkg- and one info- tar.zst member')
        for kind, member in [('payload', payload[0]), ('information', info[0])]:
            compressed = destination / f'{kind}.tar.zst'
            with z.open(member) as src, compressed.open('wb') as dst:
                shutil.copyfileobj(src, dst)
            decompressed = destination / f'{kind}.tar'
            with decompressed.open('wb') as dst:
                if stdlib_zstd is not None:
                    # Built-in Zstandard support is available on Python 3.14+.
                    with compressed.open('rb') as src, stdlib_zstd.ZstdFile(src) as decoded:
                        shutil.copyfileobj(decoded, dst)
                else:
                    try:
                        subprocess.run(['zstd', '-d', '-q', '-c', str(compressed)], stdout=dst, check=True)
                    except FileNotFoundError as ex:
                        raise RuntimeError('Python <3.14 needs the zstd utility to extract .conda files; '
                                           'no third-party Python modules are required') from ex
            with tarfile.open(decompressed) as tar:
                _extract_tar(tar, destination)
            compressed.unlink()
            decompressed.unlink()
    info_file = destination / 'info' / 'index.json'
    meta = json.loads(info_file.read_text()) if info_file.exists() else {}
    return destination, meta


def _wheel_name(name: str) -> str:
    return re.sub(r'[-_.]+', '_', name).lower()


def write_wheel(site: Path, output_dir: Path, *, platform_tag: str = 'any',
                extra_files: dict[str, bytes] | None = None,
                replace_files: dict[str, bytes] | None = None) -> Path:
    """Write wheel from site-packages; optional extra/replace files for adapters."""
    site = Path(site)
    infos = list(site.glob('*.dist-info'))
    if len(infos) != 1:
        raise ConversionError('Expected exactly one dist-info directory')
    dist = infos[0]
    msg = email.parser.Parser().parsestr((dist / 'METADATA').read_text())
    name, version = msg.get('Name'), msg.get('Version')
    if not name or not version:
        raise ConversionError('Name and Version required in METADATA')
    if not re.fullmatch(r'[A-Za-z0-9_.]+', version):
        raise ConversionError('Unsafe wheel version')
    if not re.fullmatch(r'[A-Za-z0-9_.]+', platform_tag):
        raise ConversionError('Invalid platform tag')
    wheel_data = (dist / 'WHEEL').read_text()
    if 'Tag: py3-none-any' not in wheel_data:
        raise ConversionError('Input must carry py3-none-any wheel metadata')
    added = dict(extra_files or {})
    replaced = dict(replace_files or {})
    for key in (*added, *replaced):
        _safe_member_name(key)
    excludes = {'RECORD', 'INSTALLER', 'REQUESTED', 'direct_url.json'}
    contents = {}
    for path in site.rglob('*'):
        if not path.is_file() or '__pycache__' in path.parts or path.suffix in {'.pyc', '.pyo'}:
            continue
        rel = path.relative_to(site).as_posix()
        if path.parent == dist and path.name in excludes:
            continue
        if rel in added:
            raise ConversionError(f'Extra file would overwrite existing file: {rel}')
        contents[rel] = path.read_bytes()
    for key, value in replaced.items():
        if key not in contents:
            raise ConversionError(f'Replacement does not exist: {key}')
        contents[key] = value
    contents.update(added)
    if platform_tag == 'any':
        native_suffixes = {'.so', '.dll', '.dylib', '.pyd', '.exe', '.a'}
        if any(Path(name).suffix.lower() in native_suffixes for name in contents):
            raise ConversionError('Native binary detected; cannot produce universal wheel')
    if platform_tag != 'any':
        wheel_data = re.sub(r'(?m)^Root-Is-Purelib:.*$', 'Root-Is-Purelib: false', wheel_data)
        wheel_data = re.sub(r'(?m)^Tag:.*$', f'Tag: py3-none-{platform_tag}', wheel_data)
        contents[f'{dist.name}/WHEEL'] = wheel_data.encode()
    target = Path(output_dir) / f'{_wheel_name(name)}-{version}-py3-none-{platform_tag}.whl'
    target.parent.mkdir(parents=True, exist_ok=True)
    record = f'{dist.name}/RECORD'
    if record in contents:
        del contents[record]
    rows = []
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
        for member, data in sorted(contents.items()):
            mode = 0o755 if member.endswith(('/sixs_json', '/sixs_json.exe')) else 0o644
            item = zipfile.ZipInfo(member)
            item.compress_type = zipfile.ZIP_DEFLATED
            item.external_attr = (0o100000 | mode) << 16
            z.writestr(item, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()
            rows.append((member, f'sha256={digest}', str(len(data))))
        rows.append((record, '', ''))
        buf = io.StringIO()
        csv.writer(buf, lineterminator='\n').writerows(rows)
        z.writestr(record, buf.getvalue())
    return target


def convert(source: Path, output_dir: Path) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        root, info = extract_conda(Path(source), Path(tmp))
        if info.get('subdir') not in (None, 'noarch'):
            raise ConversionError('Native Conda packages require a platform adapter')
        allowed = {'site-packages', 'python-scripts', 'info'}
        unexpected = {p.name for p in root.iterdir()} - allowed
        if unexpected:
            raise ConversionError(f'Unexpected archive paths: {unexpected}')
        if (root / 'python-scripts').exists():
            scripts = list((root / 'python-scripts').rglob('*'))
            if any(p.is_file() for p in scripts):
                raise ConversionError('Conda python-scripts cannot safely be transferred as wheel scripts')
        site = root / 'site-packages'
        if not site.is_dir():
            raise ConversionError('No site-packages found')
        return write_wheel(site, output_dir)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', nargs='?', type=Path)
    parser.add_argument('--url')
    parser.add_argument('--channel')
    parser.add_argument('--package')
    parser.add_argument('--subdir', default='noarch')
    parser.add_argument('-o', '--output-dir', type=Path, default=Path('dist'))
    args = parser.parse_args(argv)
    if sum([bool(args.archive), bool(args.url), bool(args.channel)]) != 1:
        parser.error('Specify one of archive, --url, or --channel')
    if bool(args.channel) != bool(args.package):
        parser.error('--channel and --package must be specified together')
    if args.archive:
        print(convert(args.archive, args.output_dir))
    else:
        source = download_conda_archive(args.url) if args.url else download_conda_package(args.channel, args.package, subdir=args.subdir)
        try:
            print(convert(source, args.output_dir))
        finally:
            source.unlink(missing_ok=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
