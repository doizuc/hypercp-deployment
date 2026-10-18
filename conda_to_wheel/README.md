# Conda → uv wheels

A conservative converter for Conda Python packages which already contain standard
`.dist-info` wheel metadata. **Not** a general native Conda-to-wheel conversion:
Conda and wheel dependency models are different.

Requires **only Python's standard library**. For `.conda` archives, Python 3.14+
provides built-in Zstandard decompression; on Python 3.10–3.13, the external
`zstd` command-line utility is necessary (`brew install zstd` on macOS).
`.tar.bz2` archives work without it. No Python packages or compiler are required.
The native binary audits also use platform tools (`otool` on macOS or `readelf`
on Linux); Windows PE imports are inspected using Python's standard library.

## Pure Python

```bash
python conda_to_wheel.py ocdb-client-0.2.14-py_0.conda
python conda_to_wheel.py --channel ocdb --package ocdb-client
python conda_to_wheel.py --channel conda-forge --package j6s
uv add ./dist/ocdb-0.2.14-py3-none-any.whl
```

Supports `.conda` and `.tar.bz2` archives, URL downloads, and `--channel` / `--package`
resolution using the channel's latest-package index. Rejects symlinks, unexpected paths,
non-noarch inputs, and known native extensions rather than giving them `any` tags.
Conda-only dependencies are **not** translated into PyPI requirements; check the
resulting `METADATA` and test imports in an isolated `uv` environment.

## j6s + precompiled sixs_json

```bash
# On a machine matching the target platform:
python -m packages.j6s /path/to/j6s-1.0.2-pyhd8ed1ab_0.conda \
  --sixs-archive /path/to/sixs_json-<build>.conda --subdir osx-arm64

# Or automatically fetch both archives from conda-forge:
python -m packages.j6s --subdir osx-arm64
```

Supported `--subdir`: `osx-arm64`, `osx-64`, `linux-64`, `linux-aarch64`, `win-64`.
Output is a platform-specific wheel with `j6s/bin/sixs_json[.exe]` and a patched
`j6s/wrap.py`. Python wrapper continues to accept an explicit executable path and
fall back to environment/PATH when there is no bundled executable.

**Native linking policy:** By default, building requires running on the matching
OS/architecture with `otool` (macOS) or `readelf` (Linux); Windows PE
imports are inspected directly with standard-library code.
Build fails if it finds unresolved non-system shared libraries (e.g.
`libgfortran`, `libquadmath`). The adapter does not yet bundle or rewrite these
libraries. Such packages will need a native-dependency repair stage before they
can be distributed. `--allow-unverified-binary` exists ONLY for experiments and
testing. Never publish wheels built with that flag without independently verifying
runtime libraries, minimum operating system and portable platform tags.

Linux wheels are deliberately tagged `linux_*`, NOT `manylinux_*`. Using
`auditwheel repair` and running on an appropriate build image is required for
portable manylinux wheels. For macOS check binary minimum deployment target
before asserting `macosx_11_0_arm64` / `macosx_10_9_x86_64`; use `delocate`
for non-system dylibs. For Windows, inspect and bundle non-system DLLs; the included PE parser checks
direct imports but not delay-load DLLs.

### Tests

```bash
python -m unittest discover -s conda_to_wheel/tests -v
```

The two tests download the latest `ocdb-client` and `j6s` Conda packages,
convert them to wheels, and install the resulting wheels into fresh `uv`
virtual environments. They require network access, `uv`, and the platform
tools documented above.

This project does not redistribute third-party binaries; check source licenses
and attribution obligations before publishing built wheels.
