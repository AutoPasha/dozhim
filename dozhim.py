#!/usr/bin/env python3
"""Дожим — архиватор, который сначала разжимает то, что уже сжато внутри файла
(PDF, Word, Excel, EPUB, ZIP, PNG, JPEG…), а потом жмёт всё вместе заново.

    dozhim ПАПКА_ИЛИ_ФАЙЛ ...     упаковать (получится имя.dzh)
    dozhim АРХИВ.dzh               распаковать

    dozhim pack   что... [-o архив.dzh] [-f] [-j N] [--level 1..9]
    dozhim unpack архив.dzh [-o папка] [-f]
    dozhim test   архив.dzh        проверить архив, ничего не записывая
    dozhim list   архив.dzh        что внутри
    dozhim gui                     окно с кнопками
    dozhim menu install|remove     пункты в меню правой кнопки

Каждый файл возвращается бит в бит: это проверяется при упаковке и при
распаковке (SHA-256). Повреждённый или оборванный архив распаковывается
настолько, насколько уцелел, а всё потерянное называется по именам.
"""
import argparse
import bz2
import concurrent.futures as cf
import hashlib
import json
import lzma
import mmap
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from collections import deque
from pathlib import Path

VERSION = "1.1.0"
# 9 включает в xz режим extreme: на треть больше работы ради 0,6 % размера
LEVEL = 8
MAGIC = b"DOZHIM1\n"
BLOCK_MARK = b"\xd0ZB\x01"
END_MARK = b"\xd0ZE\x01"
EXT = ".dzh"
SEGMENT = 32 << 20     # большие файлы режутся на такие части
BLOCK = 64 << 20       # столько данных жмётся одним куском (и словарь xz)
MAX_STREAM = 1 << 30   # больше этого из одного блока не разжимаем
GROWTH = 256 << 20     # насколько precomp может раздуть часть сверх четырёхкратного
PREFIX = struct.Struct("<4s8sI16s")  # метка, номер архива, длина и отпечаток заголовка


def sha(data):
    return hashlib.sha256(data).hexdigest()


def say(*args):
    print(*args, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- precomp

def find_precomp():
    exe = "precomp.exe" if os.name == "nt" else "precomp"
    here = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    for cand in (os.environ.get("DOZHIM_PRECOMP"), here / "bin" / exe, here / exe):
        if cand and Path(cand).is_file():
            return str(Path(cand).resolve())
    return shutil.which(exe)


PRECOMP = find_precomp()


def _precomp(args, data, out_name):
    """Прогнать precomp по байтам. None — не справился: упал, завис или раздувает без меры."""
    with tempfile.TemporaryDirectory(prefix="dozhim-") as d:
        Path(d, "in.bin").write_bytes(data)
        limit = GROWTH + 4 * len(data)  # «архивная бомба» не должна забить диск и память
        deadline = time.monotonic() + 120 + len(data) // 100_000
        try:
            with subprocess.Popen([PRECOMP, *args, "-o" + out_name, "in.bin"], cwd=d,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL,
                                  # без этого из оконной программы мигали бы чёрные окна
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
                while True:
                    try:
                        proc.wait(0.2)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() > deadline or folder_size(d) > limit:
                            proc.kill()
                            return None
            out = Path(d, out_name)
            if proc.returncode or out.stat().st_size > limit:
                return None
            return out.read_bytes()
        except OSError:
            return None


def folder_size(path):
    total = 0
    with os.scandir(path) as entries:
        for entry in entries:
            try:
                total += entry.stat().st_size
            except OSError:
                pass  # временный файл уже убран
    return total


def precompress(data):
    return _precomp(["-cn"], data, "out.pcf")


def restore(stream):
    return _precomp(["-r"], stream, "out.bin")


# ---------------------------------------------------------------- упаковка

def collect(inputs, skip):
    """Список (имя в архиве, путь) и пустые папки."""
    files, dirs, seen, problems = [], [], set(), []

    def add(name, path):
        if path.resolve() in skip:
            return
        if path.is_symlink() or not path.is_file():
            problems.append(f"пропущено (ссылка или особый файл): {path}")
        elif name in seen:
            problems.append(f"пропущено (два файла с одним именем): {path}")
        else:
            seen.add(name)
            files.append((name, path))

    for item in inputs:
        item = Path(item)
        if not item.exists():
            raise SystemExit(f"нет такого файла или папки: {item}")
        top = item.resolve().name
        if item.is_file():
            add(top or item.name, item.resolve())
            continue

        def failed(err):
            problems.append(f"не открылась папка: {err.filename}")

        for root, subdirs, names in os.walk(item.resolve(), onerror=failed):
            root = Path(root)
            rel = Path(top, root.relative_to(item.resolve())).as_posix()
            subdirs.sort()
            for sub in list(subdirs):
                if (root / sub).is_symlink():
                    problems.append(f"пропущено (ссылка на папку): {root / sub}")
                    subdirs.remove(sub)
            if not subdirs and not names:
                dirs.append(rel)
            for n in sorted(names):
                add(f"{rel}/{n}", root / n)
    return files, dirs, problems


def looks_like_text(data):
    head = data[:4096]
    if not head or head.startswith(b"%PDF") or b"\0" in head:
        return False
    return sum(c < 9 or 13 < c < 32 for c in head) < len(head) // 50


def is_x86(data):
    if data[:4] == b"\x7fELF":
        return data[18:19] in (b"\x03", b"\x3e")
    return data[:2] == b"MZ"


def quick(data):
    return len(lzma.compress(data, preset=1))


def prepare(seg):
    """Прочитать часть файла и решить, в каком виде её жать."""
    with open(seg["src"], "rb") as fh:
        fh.seek(seg["off"])
        data = fh.read(seg["len"])
    if len(data) != seg["len"]:
        raise OSError(f"файл изменился во время упаковки: {seg['src']}")
    stream, how, best = data, "r", quick(data)
    if PRECOMP and len(data) > 64:
        opened = precompress(data)
        if opened is not None and opened != data:
            size = quick(opened)
            # дожатие берём, только если оно заметно меньше и возвращается бит в бит
            if size < best - 64 and restore(opened) == data:
                stream, how, best = opened, "p", size
    if stream and best > len(stream) * 0.97:
        group = "store"
    elif how == "r" and is_x86(data):
        group = "x86"
    elif looks_like_text(stream):
        group = "text"
    else:
        group = "bin"
    item = [seg["name"], seg["off"], seg["size"], len(data), how, len(stream), sha(data),
            seg["mode"], seg["mtime"]]
    return group, item, stream


def compress_block(group, stream, level):
    if group == "store" or not stream:
        return "store", stream
    preset = level | lzma.PRESET_EXTREME if level == 9 else level
    lz = {"id": lzma.FILTER_LZMA2, "preset": preset,
          "dict_size": max(4096, min(len(stream), BLOCK))}
    filters = [{"id": lzma.FILTER_X86}, lz] if group == "x86" else [lz]
    best = ("xz", lzma.compress(stream, format=lzma.FORMAT_XZ, filters=filters))
    if group == "text":
        other = bz2.compress(stream, 9)
        if len(other) < len(best[1]):
            best = ("bz2", other)
    return best if len(best[1]) < len(stream) else ("store", stream)


def record(mark, aid, head):
    body = zlib.compress(json.dumps(head, separators=(",", ":")).encode("ascii"), 9)
    return PREFIX.pack(mark, aid, len(body), hashlib.sha256(body).digest()[:16]) + body


def bounded_map(pool, fn, items, window):
    """Как pool.map, но в работе не больше window задач — чтобы не съесть память."""
    queue = deque()
    for item in items:
        queue.append(pool.submit(fn, item))
        if len(queue) >= window:
            yield queue.popleft().result()
    while queue:
        yield queue.popleft().result()


def pack(inputs, out=None, force=False, jobs=None, level=LEVEL, precomp_required=True, quiet=False, progress=None):
    """progress(доля от 0 до 1) зовётся по ходу; исключение из него прерывает упаковку."""
    if precomp_required and not PRECOMP:
        raise SystemExit("не найден precomp — соберите его: sh build.sh "
                         "(или --no-precomp, тогда без дожатия)")
    jobs = jobs or min(8, os.cpu_count() or 1)
    if out is None:
        first = Path(inputs[0]).resolve()
        out = first.with_name(first.name + EXT) if first.name else Path("archive" + EXT)
    out = Path(out).resolve()
    if out.exists() and not force:
        raise SystemExit(f"{out} уже есть; -f — перезаписать")
    tmp = out.with_name(out.name + ".part")
    files, dirs, problems = collect(inputs, {out, tmp})
    files.sort(key=lambda f: (f[1].suffix.lower(), f[1].name.lower(), f[0]))

    segments = []
    for name, path in files:
        try:
            st = path.stat()
            with open(path, "rb"):
                pass
        except OSError as err:
            problems.append(f"не прочитан: {path} ({err.strerror})")
            continue
        for off in range(0, st.st_size, SEGMENT) if st.st_size else [0]:
            segments.append(dict(name=name, src=path, off=off, size=st.st_size,
                                 len=min(SEGMENT, st.st_size - off),
                                 mode=st.st_mode & 0o777, mtime=int(st.st_mtime)))
    total_files = len({s["name"] for s in segments})
    total_raw = sum(s["len"] for s in segments)

    aid = os.urandom(8)
    written = 0
    try:
        with open(tmp, "wb") as fh, cf.ThreadPoolExecutor(jobs) as readers, \
                cf.ThreadPoolExecutor(max(1, jobs // 2)) as packers:
            fh.write(MAGIC + aid)
            pending = deque()
            buffers = {}
            prepared = stored = 0  # байт исходника прочитано и уже записано в архив

            def report():
                if progress and total_raw:
                    progress((prepared + stored) / (2 * total_raw))

            def write_one():
                nonlocal written, stored
                items, job = pending.popleft()
                codec, payload = job.result()
                head = dict(codec=codec, plen=len(payload), files=total_files, items=items)
                if not written:
                    head["dirs"] = dirs
                fh.write(record(BLOCK_MARK, aid, head))
                fh.write(payload)
                written += 1
                stored += sum(i[3] for i in items)
                report()

            def flush(group):
                items, parts = buffers.pop(group, ([], []))
                pending.append((items, packers.submit(compress_block, group, b"".join(parts), level)))
                while len(pending) > max(1, jobs // 2):
                    write_one()

            done = 0
            for group, item, stream in bounded_map(readers, prepare, segments, jobs * 2):
                if group in buffers and sum(map(len, buffers[group][1])) + len(stream) > BLOCK:
                    flush(group)
                items, parts = buffers.setdefault(group, ([], []))
                items.append(item)
                parts.append(stream)
                done += 1
                prepared += item[3]
                report()
                if not quiet and sys.stderr.isatty():
                    print(f"\r{done}/{len(segments)}", end="", file=sys.stderr, flush=True)
            for group in sorted(buffers):
                flush(group)
            if not written and not pending:
                flush("store")
            while pending:
                write_one()
            fh.write(record(END_MARK, aid, dict(blocks=written, files=total_files)))
        os.replace(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()

    if not quiet:
        if sys.stderr.isatty():
            say("")
        size = out.stat().st_size
        say(f"{out.name}: файлов {total_files}, {total_raw} -> {size} байт"
            + (f" ({size / total_raw:.1%})" if total_raw else ""))
    for line in problems:
        say(line)
    return 1 if problems else 0


# ---------------------------------------------------------------- чтение

def read_record(buf, pos, aid, mark):
    """Заголовок записи по позиции; None — там не целый заголовок этого архива."""
    if pos + PREFIX.size > len(buf):
        return None
    got_mark, got_aid, size, digest = PREFIX.unpack_from(buf, pos)
    if got_mark != mark or got_aid != aid:
        return None
    body = buf[pos + PREFIX.size:pos + PREFIX.size + size]
    if len(body) != size or hashlib.sha256(body).digest()[:16] != digest:
        return None
    return json.loads(zlib.decompress(body)), pos + PREFIX.size + size


def scan(buf):
    """Пройти архив: ("block", заголовок, начало данных) … ("end", заголовок, 0).

    Номер архива берётся из первой записи, а если начало испорчено — из
    первой уцелевшей. После повреждения ищется следующая метка блока.
    """
    aid = bytes(buf[len(MAGIC):len(MAGIC) + 8])
    pos = len(MAGIC) + 8
    if not (read_record(buf, pos, aid, BLOCK_MARK)):
        probe = buf.find(BLOCK_MARK, len(MAGIC))
        while probe >= 0 and probe + PREFIX.size <= len(buf):
            cand = bytes(buf[probe + 4:probe + 12])
            if read_record(buf, probe, cand, BLOCK_MARK):
                aid, pos = cand, probe
                break
            probe = buf.find(BLOCK_MARK, probe + 1)
    while pos < len(buf):
        got = read_record(buf, pos, aid, BLOCK_MARK)
        if got:
            head, start = got
            yield "block", head, start
            pos = start + head["plen"]
            # длина блока могла измениться (вырезали кусок) — тогда ищем с начала данных
            if pos > len(buf) or (pos < len(buf) and buf[pos:pos + 4] not in (BLOCK_MARK, END_MARK)):
                pos = start
            else:
                continue
        else:
            end = read_record(buf, pos, aid, END_MARK)
            if end:
                yield "end", end[0], 0
                return
        nexts = [p for p in (buf.find(BLOCK_MARK, pos + 1), buf.find(END_MARK, pos + 1)) if p >= 0]
        if not nexts:
            return
        pos = min(nexts)


def decompress(codec, payload, expected):
    """Разжать сколько получится: у оборванного блока уцелеет начало."""
    if codec == "store":
        return bytes(payload[:expected])
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_XZ) if codec == "xz" else bz2.BZ2Decompressor()
    out, step = bytearray(), 1 << 16
    view = memoryview(payload)
    try:
        for i in range(0, len(view), step):
            if dec.eof or len(out) >= expected:
                break
            out += dec.decompress(view[i:i + step], max_length=expected - len(out))
            while not dec.needs_input and not dec.eof and len(out) < expected:
                out += dec.decompress(b"", max_length=expected - len(out))
    except (lzma.LZMAError, OSError, EOFError, ValueError):
        pass
    finally:
        view.release()
    return bytes(out)


def open_archive(path):
    fh = open(path, "rb")
    if fh.read(len(MAGIC)) != MAGIC:
        fh.seek(0)
        head = fh.read(1 << 20)
        if BLOCK_MARK not in head:
            fh.close()
            raise SystemExit(f"это не архив dozhim или у него уничтожено начало: {path}")
    return fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)


def safe_parts(name):
    parts = name.split("/")
    bad = any(p in ("", ".", "..") or "\0" in p for p in parts)
    if os.name == "nt":
        bad = bad or any("\\" in p or ":" in p for p in parts)
    return None if bad else parts


class Writer:
    """Складывает части в папку; файл появляется под своим именем, только когда цел."""

    def __init__(self, dest, force):
        self.dest, self.force = dest, force
        self.state = {}  # имя -> [временный путь, цель, осталось байт]
        dest.mkdir(parents=True, exist_ok=True)
        self.root = dest.resolve()

    def target(self, name):
        parts = safe_parts(name)
        if not parts:
            raise OSError("недопустимое имя в архиве")
        target = self.root.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.parent.resolve().is_relative_to(self.root):
            raise OSError("путь ведёт наружу из папки")
        return target

    def put(self, name, off, size, data, mode, mtime):
        if name not in self.state:
            target = self.target(name)
            if (target.exists() or target.is_symlink()) and not self.force:
                raise OSError("такой файл уже есть (-f — перезаписать)")
            fd, tmp = tempfile.mkstemp(prefix=".dozhim-", dir=target.parent)
            os.close(fd)
            self.state[name] = [Path(tmp), target, size]
        entry = self.state[name]
        with open(entry[0], "r+b") as fh:
            fh.seek(off)
            fh.write(data)
        entry[2] -= len(data)
        if entry[2] == 0:
            tmp, target, _ = self.state.pop(name)
            os.chmod(tmp, (mode & 0o777) | 0o600)
            os.utime(tmp, (mtime, mtime))
            os.replace(tmp, target)

    def close(self):
        left = list(self.state)
        for tmp, _, _ in self.state.values():
            tmp.unlink(missing_ok=True)
        self.state.clear()
        return left


def walk_archive(arc, on_file, on_dir=None, jobs=None, progress=None):
    """Проверить все части и отдать целые в on_file. Возвращает список проблем."""
    jobs = jobs or min(8, os.cpu_count() or 1)
    fh, buf = open_archive(arc)
    problems, sizes, got = [], {}, {}
    total, blocks_seen, end = None, 0, None

    def rebuild(job):
        item, stream = job
        name, off, size, raw, how, slen, digest, mode, mtime = item
        if len(stream) != slen:
            return item, None, "данные потеряны"
        data = stream
        if how == "p":
            if not PRECOMP:
                return item, None, "нужен precomp, а его нет"
            data = restore(stream)
        if data is None or len(data) != raw or sha(data) != digest:
            return item, None, "данные повреждены"
        return item, data, None

    try:
        with cf.ThreadPoolExecutor(jobs) as pool:
            for kind, head, start in scan(buf):
                if kind == "end":
                    end = head
                    break
                blocks_seen += 1
                total = head["files"]
                for d in head.get("dirs", []):
                    if on_dir:
                        try:
                            on_dir(d)
                        except OSError as err:
                            problems.append(f"{d}: {err}")
                expected = sum(i[5] for i in head["items"])
                if expected > MAX_STREAM:
                    problems.append("блок заявляет невозможный размер — пропущен")
                    continue
                payload = buf[start:start + head["plen"]]
                stream = decompress(head["codec"], payload, expected)
                jobs_list, pos = [], 0
                for item in head["items"]:
                    sizes[item[0]] = item[2]
                    jobs_list.append((item, stream[pos:pos + item[5]]))
                    pos += item[5]
                results = bounded_map(pool, rebuild, jobs_list, jobs * 2)
                for n, (item, data, why) in enumerate(results, 1):
                    if progress:
                        progress(min(1.0, (start + head["plen"] * n / len(jobs_list)) / len(buf)))
                    name, off, size, *_, mode, mtime = item
                    if why is None:
                        try:
                            on_file(name, off, size, data, mode, mtime)
                        except (OSError, OverflowError) as err:
                            why = str(err)
                    if why is None:
                        got[name] = got.get(name, 0) + len(data)
                    else:
                        problems.append(f"{name}: {why}")
        if progress:
            progress(1.0)
    finally:
        buf.close()
        fh.close()

    for name, size in sizes.items():
        if got.get(name, -1) != size and not any(p.startswith(name + ":") for p in problems):
            problems.append(f"{name}: не хватает частей")
    good = sum(1 for n, s in sizes.items() if got.get(n, -1) == s)
    if end is None:
        problems.append("архив оборван или повреждён в конце")
    elif end["blocks"] != blocks_seen:
        problems.append(f"повреждено блоков: {end['blocks'] - blocks_seen} из {end['blocks']}")
    if total is None:
        problems.append("ни один блок не читается")
    elif good < total and total > len(sizes):
        problems.append(f"имена ещё {total - len(sizes)} файлов прочитать не удалось")
    return problems, good, total or 0


def default_dest(arc):
    """Рядом с архивом; если там уже есть что-то с теми же именами — в новую папку."""
    fh, buf = open_archive(arc)
    try:
        tops = set()
        for kind, head, _ in scan(buf):
            if kind == "block":
                tops.update(i[0].split("/")[0] for i in head["items"])
                tops.update(d.split("/")[0] for d in head.get("dirs", []))
    finally:
        buf.close()
        fh.close()
    base = arc.resolve().parent
    stem = arc.name[:-len(EXT)] if arc.name.lower().endswith(EXT) else arc.name + ".out"
    if len(tops) == 1 and not any(os.path.lexists(base / t) for t in tops):
        return base
    dest, n = base / stem, 1
    while os.path.lexists(dest):
        n += 1
        dest = base / f"{stem}-{n}"
    return dest


def unpack(arc, out=None, force=False, quiet=False, progress=None):
    arc = Path(arc)
    dest = Path(out) if out else default_dest(arc)
    writer = Writer(dest, force)

    def on_dir(name):
        writer.target(name).mkdir(exist_ok=True)

    try:
        problems, good, total = walk_archive(arc, writer.put, on_dir, progress=progress)
    finally:
        writer.close()
    for line in problems:
        say(line)
    if not quiet:
        say(f"восстановлено бит в бит: {good} из {total} -> {dest}")
    return 1 if problems else 0


def test(arc, quiet=False):
    problems, good, total = walk_archive(Path(arc), lambda *a: None)
    for line in problems:
        say(line)
    if not quiet:
        say(f"цело: {good} из {total}")
    return 1 if problems else 0


def contents(arc):
    """{имя в архиве: размер}."""
    fh, buf = open_archive(arc)
    files = {}
    try:
        for kind, head, _ in scan(buf):
            if kind == "block":
                for item in head["items"]:
                    files[item[0]] = item[2]
    finally:
        buf.close()
        fh.close()
    return files


def listing(arc):
    files = contents(arc)
    for name in sorted(files):
        print(f"{files[name]:>14}  {name}".encode("utf-8", "replace").decode())
    return 0


def wants_window(argv):
    """Окно: просили явно или Linux запустил без слов и не из терминала."""
    if argv[:1] in (["gui"], ["menu"], ["open"], ["unpack-folder"]):
        return True
    return (not argv and os.name != "nt" and sys.stdin is not None and not sys.stdin.isatty()
            and bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if wants_window(argv):
        import gui
        return gui.main(argv[1:] if argv[:1] == ["gui"] else argv)
    commands = ("pack", "unpack", "test", "list")
    if argv and argv[0] not in commands and not argv[0].startswith("-"):
        is_archive = len(argv) == 1 and argv[0].lower().endswith(EXT) and Path(argv[0]).is_file()
        argv.insert(0, "unpack" if is_archive else "pack")
    p = argparse.ArgumentParser(prog="dozhim", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd")
    a = sub.add_parser("pack", help="упаковать")
    a.add_argument("inputs", nargs="+")
    a.add_argument("-o", "--out")
    a.add_argument("-f", "--force", action="store_true")
    a.add_argument("-j", "--jobs", type=int)
    a.add_argument("--level", type=int, default=LEVEL, choices=range(1, 10), metavar="1..9",
                   help=f"сила сжатия, по умолчанию {LEVEL}; 9 — чуть меньше, но заметно дольше")
    a.add_argument("--no-precomp", action="store_true", help="без дожатия")
    a = sub.add_parser("unpack", help="распаковать")
    a.add_argument("archive")
    a.add_argument("-o", "--out")
    a.add_argument("-f", "--force", action="store_true")
    for name, text in (("test", "проверить"), ("list", "показать содержимое")):
        sub.add_parser(name, help=text).add_argument("archive")
    args = p.parse_args(argv)
    if args.cmd is None:
        p.print_help()
        return 2
    try:
        if args.cmd == "pack":
            if args.no_precomp:
                global PRECOMP
                PRECOMP = None
            return pack(args.inputs, args.out, args.force, args.jobs, args.level,
                        precomp_required=not args.no_precomp)
        if args.cmd == "unpack":
            return unpack(args.archive, args.out, args.force)
        if args.cmd == "test":
            return test(args.archive)
        return listing(args.archive)
    except OSError as err:
        say(f"ошибка: {err}")
        return 2
    except KeyboardInterrupt:
        say("прервано")
        return 130


def pause_if_own_window():
    """Windows: при перетаскивании на значок окно не должно исчезнуть раньше, чем прочитают."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return
    import ctypes
    ids = (ctypes.c_uint * 4)()
    if ctypes.windll.kernel32.GetConsoleProcessList(ids, 4) <= 2:
        input("\nEnter — закрыть")


if __name__ == "__main__":
    code = 2
    try:
        code = main()
    finally:
        pause_if_own_window()
    sys.exit(code)
