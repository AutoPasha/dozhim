"""Проверки dozhim: бит в бит, порча и обрыв архива, чужие пути.

    python3 -m unittest discover -s tests
"""
import gzip
import io
import errno
import os
import random
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import dozhim  # noqa: E402


def quiet(fn, *args, **kw):
    log = io.StringIO()
    with redirect_stderr(log):
        code = fn(*args, **kw)
    return code, log.getvalue()


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def sample(root):
    rnd = random.Random(1)
    words = [bytes(rnd.choices(b"abcdefgh", k=rnd.randint(2, 9))) for _ in range(500)]

    def text(n):
        return b" ".join(rnd.choices(words, k=n))

    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as arc:
        for i in range(5):
            arc.writestr(f"{i}.txt", text(3000))
    files = {
        "пустой": b"",
        "один байт": b"x",
        "текст.txt": text(20000),
        "вложенная/глубже/ещё.log": text(5000),
        "случайный.dat": rnd.randbytes(200_000),
        "архив.zip": z.getvalue(),
        "лог.gz": gzip.compress(text(20000), 6),
        "программа": b"\x7fELF" + bytes(14) + b"\x3e\x00" + text(3000),
        "нули.bin": bytes(300_000),
        "имя с пробелом и 'кавычкой'.md": text(100),
    }
    for name, data in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    (root / "пустая папка").mkdir()
    return files


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.src = self.tmp / "src"
        self.src.mkdir()
        self.files = sample(self.src)
        self.arc = self.tmp / "a.dzh"

    def pack(self, **kw):
        code, log = quiet(dozhim.pack, [self.src], self.arc, precomp_required=False, **kw)
        self.assertEqual(code, 0, log)

    def unpack(self, name="out", **kw):
        out = self.tmp / name
        code, log = quiet(dozhim.unpack, self.arc, out, **kw)
        return code, log, out


class RoundTrip(Base):
    def test_all_files_bit_for_bit(self):
        self.pack()
        code, log, out = self.unpack()
        self.assertEqual(code, 0, log)
        self.assertEqual(tree(out / "src"), self.files)
        self.assertTrue((out / "src" / "пустая папка").is_dir())
        self.assertEqual(quiet(dozhim.test, self.arc)[0], 0)

    def test_big_files_split_into_parts(self):
        with mock.patch.object(dozhim, "SEGMENT", 7000), mock.patch.object(dozhim, "BLOCK", 20000):
            self.pack()
        code, log, out = self.unpack()
        self.assertEqual(code, 0, log)
        self.assertEqual(tree(out / "src"), self.files)

    @unittest.skipUnless(dozhim.PRECOMP, "precomp не собран")
    def test_precomp_gives_gain(self):
        self.pack()
        with_pre = self.arc.stat().st_size
        with mock.patch.object(dozhim, "PRECOMP", None):
            self.pack(force=True)
        self.assertLess(with_pre, self.arc.stat().st_size)

    @unittest.skipUnless(dozhim.PRECOMP, "precomp не собран")
    def test_archive_bomb_is_left_as_is(self):
        data = gzip.compress(bytes(20 << 20), 9)
        with mock.patch.object(dozhim, "GROWTH", 1 << 20):
            self.assertIsNone(dozhim.precompress(data))
        (self.src / "бомба.gz").write_bytes(data)
        self.files["бомба.gz"] = data
        with mock.patch.object(dozhim, "GROWTH", 1 << 20):
            self.pack()
        code, log, out = self.unpack()
        self.assertEqual(code, 0, log)
        self.assertEqual(tree(out / "src"), self.files)

    def test_single_file_and_auto_command(self):
        one = self.src / "текст.txt"
        self.addCleanup(os.chdir, os.getcwd())  # Windows не удаляет папку, в которой стоим
        os.chdir(self.tmp)
        extra = [] if dozhim.PRECOMP else ["--no-precomp"]
        self.assertEqual(quiet(dozhim.main, ["pack", str(one), *extra])[0], 0)
        arc = self.src / "текст.txt.dzh"
        self.assertEqual(quiet(dozhim.main, [str(arc)])[0], 0)
        # рядом уже есть такой файл, поэтому распаковка ушла в новую папку
        self.assertEqual((self.src / "текст.txt-2" / "текст.txt").read_bytes(), one.read_bytes())

    def test_existing_archive_and_files_are_not_overwritten(self):
        self.pack()
        with self.assertRaises(SystemExit):
            quiet(dozhim.pack, [self.src], self.arc, precomp_required=False)
        (self.tmp / "out" / "src").mkdir(parents=True)
        (self.tmp / "out" / "src" / "один байт").write_bytes(b"mine")
        code, log, out = self.unpack()
        self.assertEqual(code, 1)
        self.assertIn("уже есть", log)
        self.assertEqual((out / "src" / "один байт").read_bytes(), b"mine")

    @unittest.skipIf(os.name == "nt", "только Unix")
    def test_non_utf8_name_and_symlink(self):
        raw = os.fsencode(self.src) + b"/\xff\xfe.bin"
        try:
            with open(raw, "wb") as fh:
                fh.write(b"abc")
        except OSError as err:
            if err.errno != errno.EILSEQ:
                raise
            raw = None  # APFS на Mac таких имён не принимает, проверяем только ссылку
            (self.src / "обычный").write_bytes(b"abc")
        os.symlink("/etc/hostname", self.src / "ссылка")
        code, log = quiet(dozhim.pack, [self.src], self.arc, precomp_required=False)
        self.assertEqual(code, 1)
        self.assertIn("ссылка", log)
        code, log, out = self.unpack()
        self.assertEqual(code, 0, log)
        name = b"\xff\xfe.bin" if raw else "обычный".encode()
        with open(os.fsencode(out / "src") + b"/" + name, "rb") as fh:
            self.assertEqual(fh.read(), b"abc")


class Damage(Base):
    def setUp(self):
        super().setUp()
        with mock.patch.object(dozhim, "SEGMENT", 40000), mock.patch.object(dozhim, "BLOCK", 60000):
            self.pack()
        self.good = self.arc.read_bytes()

    def check(self, broken, label):
        """Что бы ни случилось: нет падения, нет чужих байтов, о потере сказано."""
        self.arc.write_bytes(broken)
        out = self.tmp / f"d{label}"
        try:
            code, log = quiet(dozhim.unpack, self.arc, out)
        except SystemExit:
            return 0, 1
        restored = tree(out)
        for name, data in restored.items():
            self.assertEqual(data, self.files[name.removeprefix("src/")], f"{label}: {name}")
        if len(restored) < len(self.files):
            self.assertEqual(code, 1, f"{label}: потеря без ошибки")
            self.assertTrue(log.strip())
        return len(restored), code

    def test_truncated_at_many_points(self):
        kept = []
        for i in range(41):
            n = len(self.good) * i // 40
            count, code = self.check(self.good[:n], f"t{i}")
            kept.append(count)
        self.assertEqual(kept[-1], len(self.files))
        self.assertGreater(kept[-2], len(self.files) // 2)
        self.assertEqual(kept, sorted(kept), "чем больше уцелело архива, тем больше файлов")

    def test_flipped_bytes(self):
        rnd = random.Random(2)
        for i in range(120):
            broken = bytearray(self.good)
            for _ in range(rnd.choice((1, 1, 4))):
                broken[rnd.randrange(len(broken))] ^= 1 << rnd.randrange(8)
            self.check(bytes(broken), f"f{i}")

    def test_cut_out_middle_and_broken_start(self):
        n = len(self.good)
        count, code = self.check(self.good[:n // 3] + self.good[n // 3 + 5000:], "cut")
        self.assertGreater(count, 0)
        self.assertEqual(code, 1)
        count, code = self.check(bytes(64) + self.good[64:], "start")
        self.assertGreater(count, 0)
        self.assertEqual(code, 1)
        self.check(self.good + b"tail", "tail")

    def test_not_an_archive(self):
        self.arc.write_bytes(b"hello")
        with self.assertRaises(SystemExit):
            dozhim.test(self.arc)


class Hostile(Base):
    def forged(self, name):
        data = b"evil"
        item = [name, 0, len(data), len(data), "r", len(data), dozhim.sha(data), 0o644, 0]
        aid = bytes(8)
        head = dict(codec="store", plen=len(data), files=1, items=[item])
        self.arc.write_bytes(dozhim.MAGIC + aid + dozhim.record(dozhim.BLOCK_MARK, aid, head) + data
                             + dozhim.record(dozhim.END_MARK, aid, dict(blocks=1, files=1)))

    def test_paths_cannot_leave_folder(self):
        for name in ("../evil", "/tmp/dozhim-evil", "a/../../evil", "a//b", "."):
            self.forged(name)
            code, log, out = self.unpack()
            self.assertEqual(code, 1, name)
            self.assertFalse((self.tmp / "evil").exists())
            self.assertFalse(Path("/tmp/dozhim-evil").exists())

    @unittest.skipIf(os.name == "nt", "только Unix")
    def test_symlink_inside_destination(self):
        (self.tmp / "elsewhere").mkdir()
        (self.tmp / "out").mkdir()
        os.symlink(self.tmp / "elsewhere", self.tmp / "out" / "link")
        self.forged("link/evil")
        code, log, out = self.unpack(force=True)
        self.assertEqual(code, 1)
        self.assertEqual(list((self.tmp / "elsewhere").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
