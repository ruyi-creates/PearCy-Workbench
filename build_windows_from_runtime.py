"""Repackage PearCy's Windows x64 runtime with this version's complete application source.

Run with Python 3.12 on a build host. The seed must be the project's v4.5.4
Windows executable, which provides the PyInstaller bootloader and native DLLs.
"""
import argparse
import marshal
from pathlib import Path
import struct
import sys
import zlib

MAGIC = b'MEI\x0c\x0b\x0a\x0b\x0e'
COOKIE = struct.Struct('!8sIIII64s')
ENTRY = struct.Struct('!IIIIBc')
SOURCE = Path(__file__).resolve().parent

BOOTSTRAP = '''
import sys
from pathlib import Path
from importlib import abc, machinery

source = Path(sys._MEIPASS) / "pearcy_src"

class PearCySourceFinder(abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.partition(".")[0] not in {"app", "intake", "client_paths", "native_frame", "difflib"}:
            return None
        return machinery.PathFinder.find_spec(fullname, [str(source)] if path is None else path)

sys.meta_path.insert(0, PearCySourceFinder())
__file__ = str(source / "desktop.py")
exec(compile(Path(__file__).read_bytes(), __file__, "exec"), globals())
'''


def split_archive(data):
    index = data.rfind(MAGIC)
    if index < 0:
        raise ValueError("Missing PyInstaller archive")
    _, total, toc_offset, toc_size, python, library = COOKIE.unpack_from(data, index)
    if python != 312 or library.rstrip(b'\0') != b'python312.dll':
        raise ValueError("Expected Windows Python 3.12 runtime")
    base = index + COOKIE.size - total
    toc = base + toc_offset
    if not 0 < base < toc or toc + toc_size != index:
        raise ValueError("Invalid archive table")
    entries = []
    while toc < index:
        length, offset, packed, unpacked, compressed, kind = ENTRY.unpack_from(data, toc)
        name = data[toc + ENTRY.size:toc + length].split(b'\0', 1)[0].decode()
        entries.append((name, kind, compressed, unpacked, data[base + offset:base + offset + packed]))
        toc += length
    return base, python, library, entries


def write_package(seed, destination):
    if sys.version_info[:2] != (3, 12):
        raise SystemExit('Build with Python 3.12 for compatible executable bytecode.')
    data = seed.read_bytes()
    if data[:2] != b'MZ' or struct.unpack_from('<H', data, struct.unpack_from('<I', data, 60)[0]+4)[0] != 0x8664:
        raise ValueError('Expected Windows x64 PE seed')
    base, python, library, entries = split_archive(data)
    entries = [entry for entry in entries if not entry[0].startswith('pearcy_src\\')]
    launch = marshal.dumps(compile(BOOTSTRAP, 'desktop.py', 'exec'))
    index = next(i for i, item in enumerate(entries) if item[:2] == ('desktop', b's'))
    entries[index] = ('desktop', b's', 1, len(launch), zlib.compress(launch))
    files = [SOURCE / name for name in ('desktop.py', 'app.py', 'client_paths.py', 'native_frame.py', 'difflib.py', 'app.ico', 'app-icon.png')]
    files += [p for p in (SOURCE/'intake').iterdir() if p.suffix in ('.py','.js','.css','.html')]
    for path in sorted(files):
        content = path.read_bytes()
        if path.suffix == '.py':
            compile(content, str(path), 'exec')
        name = 'pearcy_src\\' + str(path.relative_to(SOURCE)).replace('/', '\\')
        entries.append((name, b'x', 1, len(content), zlib.compress(content)))
    archive = bytearray()
    toc = bytearray()
    for name, kind, compressed, unpacked, content in entries:
        encoded = name.encode() + b'\0'
        size = (ENTRY.size + len(encoded) + 15) // 16 * 16
        toc.extend(ENTRY.pack(size, len(archive), len(content), unpacked, compressed, kind))
        toc.extend(encoded.ljust(size-ENTRY.size, b'\0'))
        archive.extend(content)
    cookie = COOKIE.pack(MAGIC, len(archive)+len(toc)+COOKIE.size, len(archive), len(toc), python, library)
    result = data[:base] + archive + toc + cookie
    _, _, _, readback = split_archive(result)
    assert readback == entries
    destination.write_bytes(result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('seed', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    write_package(args.seed, args.destination)
