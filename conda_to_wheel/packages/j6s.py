#!/usr/bin/env python3
"""Bundle a precompiled conda-forge sixs_json binary into a j6s wheel.

The script never compiles Fortran. It FAILS CLOSED for unresolved native runtime
libraries and cannot certify cross-platform portability without native tools.

Example:
 python -m packages.j6s j6s-1.0.2-pyhd8ed1ab_0.conda \
   --sixs-archive sixs_json-1.0.0-...conda --subdir osx-arm64
"""
from __future__ import annotations

import argparse
import struct
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from conda_to_wheel.conda_to_wheel import ConversionError, download_conda_package, extract_conda, write_wheel

PLATFORMS = {
    'osx-arm64': 'macosx_11_0_arm64',
    'osx-64': 'macosx_10_9_x86_64',
    'linux-64': 'linux_x86_64',  # Not manylinux: no auditwheel certification.
    'linux-aarch64': 'linux_aarch64',
    'win-64': 'win_amd64',
}

# Linux requires more than successful linking for portable manylinux compliance.
LINUX_SYSTEM = {'linux-vdso.so.1', 'libc.so.6', 'libm.so.6', 'libpthread.so.0',
                'libdl.so.2', 'librt.so.1', 'ld-linux-x86-64.so.2',
                'ld-linux-aarch64.so.1'}
WIN_SYSTEM = {'kernel32.dll', 'user32.dll', 'advapi32.dll', 'ntdll.dll',
              'msvcrt.dll', 'ucrtbase.dll', 'vcruntime140.dll'}


def host_subdir() -> str | None:
    osname = sys.platform
    arch = platform.machine().lower()
    if osname == 'darwin':
        return 'osx-arm64' if arch == 'arm64' else 'osx-64' if arch == 'x86_64' else None
    if osname.startswith('linux'):
        return 'linux-aarch64' if arch in {'aarch64', 'arm64'} else 'linux-64' if arch == 'x86_64' else None
    if osname == 'win32' and arch in {'amd64', 'x86_64'}:
        return 'win-64'
    return None


def _windows_imports(path: Path) -> set[str]:
    """Read the PE import table with the standard library (no pefile needed).

    Reject malformed/truncated executables rather than declaring them safe.
    This checks direct imports, not delay-load or dynamically loaded DLLs.
    """
    blob = path.read_bytes()

    def u16(pos):
        if pos < 0 or pos + 2 > len(blob):
            raise ConversionError('Truncated PE executable')
        return struct.unpack_from('<H', blob, pos)[0]

    def u32(pos):
        if pos < 0 or pos + 4 > len(blob):
            raise ConversionError('Truncated PE executable')
        return struct.unpack_from('<I', blob, pos)[0]

    if blob[:2] != b'MZ':
        raise ConversionError('Not a Windows PE executable')
    pe = u32(0x3c)
    if blob[pe:pe + 4] != b'PE\0\0':
        raise ConversionError('Invalid PE header')
    sections = u16(pe + 6)
    optional_size = u16(pe + 20)
    opt = pe + 24
    magic = u16(opt)
    if magic not in (0x10b, 0x20b):
        raise ConversionError('Unsupported PE optional header')
    data_directory = opt + (96 if magic == 0x10b else 112)
    if data_directory + 16 > opt + optional_size:
        raise ConversionError('PE import directory is missing')
    import_rva = u32(data_directory + 8)
    import_size = u32(data_directory + 12)
    section_start = opt + optional_size

    def file_offset(rva):
        if not rva:
            raise ConversionError('Invalid PE RVA')
        for idx in range(sections):
            pos = section_start + 40 * idx
            virtual_size = u32(pos + 8)
            virtual_addr = u32(pos + 12)
            raw_size = u32(pos + 16)
            raw_addr = u32(pos + 20)
            if virtual_addr <= rva < virtual_addr + max(virtual_size, raw_size):
                offset = raw_addr + rva - virtual_addr
                if offset >= len(blob):
                    raise ConversionError('PE import offset out of bounds')
                return offset
        raise ConversionError('PE RVA cannot be resolved')

    if import_rva == 0:
        return set()
    start = file_offset(import_rva)
    result = set()
    # Each import descriptor is 20 bytes; cap at the declared directory size.
    for pos in range(start, start + import_size, 20):
        if pos + 20 > len(blob):
            raise ConversionError('Truncated PE import table')
        descriptor = struct.unpack_from('<IIIII', blob, pos)
        if descriptor == (0, 0, 0, 0, 0):
            return result
        offset = file_offset(descriptor[3])
        end = blob.find(b'\0', offset)
        if end < 0:
            raise ConversionError('Unterminated DLL name')
        result.add(blob[offset:end].decode('ascii', errors='replace').lower())
    raise ConversionError('PE import table not terminated')


def _inspect_native(executable: Path, subdir: str, *, allow_unverified: bool = False) -> None:
    """Reject binaries whose direct native dependencies are not known system libraries.

    This is a preliminary audit only: runtime portability and minimum OS versions
    must still be independently checked before publishing a wheel.
    """
    if allow_unverified:
        return
    if host_subdir() != subdir:
        raise ConversionError('Native runtime audit requires matching host platform; use CI per target platform')
    if subdir.startswith('linux'):
        if not shutil.which('readelf'):
            raise ConversionError('readelf required to inspect Linux native dependencies')
        result = subprocess.run(['readelf', '-d', str(executable)], capture_output=True, text=True, check=True)
        needed = set(re.findall(r'\(NEEDED\).*?\[(.*?)\]', result.stdout))
        if not needed and executable.read_bytes()[:4] != b'\x7fELF':
            raise ConversionError('Not an ELF binary')
        unresolved = needed - LINUX_SYSTEM
        if unresolved:
            raise ConversionError(f'External Linux libraries require bundling and RPATH repair: {sorted(unresolved)}')
    elif subdir.startswith('osx'):
        if not shutil.which('otool'):
            raise ConversionError('otool required to inspect macOS libraries')
        result = subprocess.run(['otool', '-L', str(executable)], capture_output=True, text=True, check=True)
        libs = [line.strip().split(' (compatibility', 1)[0] for line in result.stdout.splitlines()[1:] if line.strip()]
        bad = [lib for lib in libs if not lib.startswith(('/usr/lib/', '/System/Library/'))]
        if bad:
            raise ConversionError(f'External macOS dylibs require bundling and install-name repair: {bad}')
    else:
        dlls = _windows_imports(executable)
        unresolved = {dll for dll in dlls if dll not in WIN_SYSTEM and not dll.startswith(('api-ms-win-', 'ext-ms-win-'))}
        if unresolved:
            raise ConversionError(f'External Windows DLLs require bundling: {sorted(unresolved)}')


def _find_sixs_binary(root: Path, subdir: str) -> Path:
    name = 'sixs_json.exe' if subdir.startswith('win') else 'sixs_json'
    preferred = root / ('Library/bin' if subdir.startswith('win') else 'bin') / name
    if preferred.is_file():
        return preferred
    matches = [p for p in root.rglob(name) if p.is_file() and 'info' not in p.parts]
    if len(matches) != 1:
        raise ConversionError(f'Expected one {name} executable, found {len(matches)}')
    return matches[0]


def _patch_wrapper(original: bytes) -> bytes:
    text = original.decode('utf-8')
    needle = '        # Look in the environment'
    if text.count(needle) != 1 or 'exe_name = "sixs_json.exe"' not in text:
        raise ConversionError('Unsupported j6s/wrap.py version; cannot patch executable lookup')
    insertion = '''        # Executable shipped in platform-specific wheels.
        bundled = Path(__file__).resolve().parent / "bin" / exe_name
        if bundled.is_file():
            return str(bundled)

'''
    return text.replace(needle, insertion + needle, 1).encode('utf-8')


def build_j6s(j6s_archive: Path, sixs_archive: Path, subdir: str, output_dir: Path,
              *, allow_unverified: bool = False) -> Path:
    if subdir not in PLATFORMS:
        raise ConversionError(f'Unsupported platform: {subdir}')
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        python_root, py_meta = extract_conda(j6s_archive, work / 'python')
        native_root, native_meta = extract_conda(sixs_archive, work / 'native')
        if py_meta.get('name') not in (None, 'j6s') or py_meta.get('subdir') not in (None, 'noarch'):
            raise ConversionError('Python archive must be the noarch j6s package')
        if native_meta.get('name') not in (None, 'sixs_json'):
            raise ConversionError('Native archive must be sixs_json')
        if native_meta.get('subdir') and native_meta['subdir'] != subdir:
            raise ConversionError(f'Conda package built for {native_meta["subdir"]}, not {subdir}')
        exe = _find_sixs_binary(native_root, subdir)
        _inspect_native(exe, subdir, allow_unverified=allow_unverified)
        site = python_root / 'site-packages'
        wrapper = site / 'j6s' / 'wrap.py'
        if not wrapper.exists():
            raise ConversionError('j6s/wrap.py missing')
        binary_name = 'sixs_json.exe' if subdir.startswith('win') else 'sixs_json'
        # The j6s Conda runtime dependency sixs_json is satisfied by bundled binary.
        # Its *Python* metadata is preserved (the Conda dependency is not written to wheels).
        return write_wheel(site, output_dir, platform_tag=PLATFORMS[subdir],
                           extra_files={f'j6s/bin/{binary_name}': exe.read_bytes()},
                           replace_files={'j6s/wrap.py': _patch_wrapper(wrapper.read_bytes())})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('j6s_archive', type=Path, nargs='?')
    parser.add_argument('--sixs-archive', type=Path)
    parser.add_argument('--subdir', choices=PLATFORMS, default=host_subdir())
    parser.add_argument('--channel', default='conda-forge')
    parser.add_argument('-o', '--output-dir', type=Path, default=Path('dist'))
    parser.add_argument('--allow-unverified-binary', action='store_true',
                        help='UNSAFE: skip native linkage checks; output may be unusable')
    args = parser.parse_args(argv)
    if not args.subdir:
        parser.error('Specify --subdir')
    downloaded = []
    try:
        j6s = args.j6s_archive
        if j6s is None:
            j6s = download_conda_package(args.channel, 'j6s', subdir='noarch')
            downloaded.append(j6s)
        sixs = args.sixs_archive
        if sixs is None:
            sixs = download_conda_package(args.channel, 'sixs_json', subdir=args.subdir)
            downloaded.append(sixs)
        print(build_j6s(j6s, sixs, args.subdir, args.output_dir,
                        allow_unverified=args.allow_unverified_binary))
    finally:
        for item in downloaded:
            item.unlink(missing_ok=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
