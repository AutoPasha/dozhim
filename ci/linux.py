"""Готовый файл под Linux: ставит меню, пакует скриптом из меню, снимает окна (нужен экран).

    xvfb-run python ci/linux.py out/dozhim-linux-x86_64
"""
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gui  # noqa: E402

exe = Path(sys.argv[1]).resolve()
exe.chmod(0o755)
shots = Path("kadry").resolve()
shots.mkdir(exist_ok=True)
tmp = Path(tempfile.mkdtemp())
demo = tmp / "Документы"
demo.mkdir()
for i in range(3):
    (demo / f"отчёт {i}.txt").write_text("договор поставка оплата\n" * 20000, encoding="utf-8")
env = dict(os.environ, XDG_DATA_HOME=str(tmp / "data"))


def window(cmd, picture, ready=lambda: True):
    job = subprocess.Popen(cmd, env=env, start_new_session=True)
    end = time.time() + 60
    while not ready() and time.time() < end:
        time.sleep(0.5)
    time.sleep(6)
    assert job.poll() is None and ready(), f"окно не появилось: {cmd}"
    ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).save(shots / picture)
    os.killpg(job.pid, signal.SIGKILL)
    job.wait()


subprocess.run([exe, "menu", "install"], env=env, check=True, timeout=120)
script = tmp / "data/nautilus/scripts" / gui.PACK_LABEL
assert script.is_file()
arc = tmp / "Документы.dzh"
window([script, demo], "linux-gotovo.png", arc.exists)
window([exe, "open", arc], "linux-arhiv.png")
window([exe, "gui"], "linux-glavnoe.png")
subprocess.run([exe, "menu", "remove"], env=env, check=True, timeout=120)
assert not script.exists()
print("меню и окна под Linux пройдены")
