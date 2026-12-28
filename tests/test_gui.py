"""Проверки меню правой кнопки и помощников окна: без экрана, на любой системе."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import dozhim  # noqa: E402
import gui  # noqa: E402

CHILD = ("import json,sys;sys.path.insert(0,sys.argv[1]);import gui;"
         "print(json.dumps(gui.collect_selection(sys.argv[2:])))")


class Names(unittest.TestCase):
    def test_one_and_many(self):
        with tempfile.TemporaryDirectory() as t:
            folder = Path(t).resolve() / "Документы"
            folder.mkdir()
            a, b = folder / "a.pdf", folder / "b.pdf"
            a.write_bytes(b"a")
            b.write_bytes(b"b")
            self.assertEqual(gui.archive_name([a]), folder / "a.pdf.dzh")
            self.assertEqual(gui.archive_name([a, b]), folder / "Документы.dzh")
            (folder / "Документы.dzh").write_bytes(b"x")
            self.assertEqual(gui.archive_name([a, b]).name, "Документы (2).dzh")


class Selection(unittest.TestCase):
    def test_many_starts_make_one_list(self):
        """Проводник запускает программу по разу на файл: список получает только один."""
        with tempfile.TemporaryDirectory() as t:
            env = dict(os.environ, TMPDIR=t, TEMP=t, TMP=t, PYTHONUTF8="1")
            paths = [str(Path(t).resolve() / f"f{i}.pdf") for i in range(8)]
            procs = [subprocess.Popen([sys.executable, "-c", CHILD, str(HERE), p],
                                      env=env, stdout=subprocess.PIPE, text=True) for p in paths]
            got = [json.loads(p.communicate(timeout=60)[0]) for p in procs]
            self.assertEqual([g for g in got if g is not None], [sorted(paths)])


class Progress(unittest.TestCase):
    def test_share_grows_to_one_and_cancel_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "src"
            src.mkdir()
            for i in range(5):
                (src / f"{i}.txt").write_bytes(b"abc " * 5000 * (i + 1))
            arc, seen = Path(t) / "a.dzh", []
            dozhim.pack([src], arc, quiet=True, precomp_required=False, progress=seen.append)
            self.assertEqual(seen, sorted(seen))
            self.assertAlmostEqual(seen[-1], 1.0)
            seen = []
            dozhim.unpack(arc, Path(t) / "back", quiet=True, progress=seen.append)
            self.assertEqual(seen, sorted(seen))
            self.assertEqual(seen[-1], 1.0)

            def stop(share):
                raise gui.Cancelled

            with self.assertRaises(gui.Cancelled):
                dozhim.pack([src], Path(t) / "b.dzh", quiet=True, precomp_required=False, progress=stop)
            self.assertEqual(sorted(p.name for p in Path(t).iterdir()), ["a.dzh", "back", "src"])


@unittest.skipIf(os.name == "nt" or sys.platform == "darwin", "меню Linux")
class LinuxMenu(unittest.TestCase):
    def test_install_runs_with_all_files_and_removes(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, XDG_DATA_HOME=t), \
                mock.patch.object(gui, "linux_refresh"):
            log = Path(t) / "log"
            app = Path(t) / "Мои программы" / "it's dozhim"
            app.parent.mkdir()
            app.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{log}"\n')
            app.chmod(0o755)
            gui.linux_install([str(app)])
            script = Path(t) / "nautilus/scripts" / gui.PACK_LABEL
            subprocess.run([str(script), "один файл.pdf", "второй.docx"], check=True)
            self.assertEqual(log.read_text().splitlines(), ["pack", "один файл.pdf", "второй.docx"])
            self.assertTrue(gui.menu_installed())
            gui.menu_remove()
            self.assertFalse(gui.menu_installed())
            self.assertFalse(script.exists())


if __name__ == "__main__":
    unittest.main()
