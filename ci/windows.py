"""Проход по настоящему проводнику Windows: меню правой кнопки, упаковка, открытие, распаковка.

    python ci/windows.py out/Dozhim-windows.exe out/dozhim-windows-x86_64.exe

Снимки экрана складываются в kadry/.
"""
import hashlib
import os
import random
import shutil
import subprocess
import sys
import time
import winreg
from pathlib import Path

import docx
import openpyxl
from PIL import ImageGrab
from pywinauto import Desktop, keyboard

window_exe, console_exe = (Path(a).resolve() for a in sys.argv[1:3])
shots = Path("kadry").resolve()
shots.mkdir(exist_ok=True)
demo = Path("C:/proba/Документы")
shutil.rmtree(demo.parent, ignore_errors=True)
demo.mkdir(parents=True)

rnd = random.Random(7)
WORDS = "договор поставка оплата срок сумма акт отчёт клиент заказ склад товар услуга".split()


def phrase(n):
    return " ".join(rnd.choices(WORDS, k=n))


for name in ("Договор.docx", "Акт.docx"):
    d = docx.Document()
    for _ in range(600):
        d.add_paragraph(phrase(18))
    d.save(demo / name)
book = openpyxl.Workbook()
for _ in range(6000):
    book.active.append([rnd.randint(1, 10**6), phrase(3), rnd.random()])
book.save(demo / "Отчёт.xlsx")
want = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in demo.iterdir()}


def shot(name):
    ImageGrab.grab().save(shots / name)
    print("снимок", name, flush=True)


def wait(what, check, seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.5)
    shot("ne-dozhdalis.png")
    raise SystemExit(f"не дождались: {what}")


def explorer(*args):
    subprocess.Popen(["explorer", *args])
    time.sleep(7)
    win = Desktop(backend="uia").window(class_name="CabinetWClass", found_index=0)
    win.wait("visible", 60)
    win.set_focus()
    time.sleep(1)
    return win


def context_menu(picture):
    keyboard.send_keys("+{F10}")
    time.sleep(3)
    shot(picture)


def click_item(title):
    for w in Desktop(backend="uia").windows():
        for item in w.descendants(control_type="MenuItem"):
            if item.window_text() == title:
                item.click_input()
                return
    raise SystemExit(f"в меню нет пункта «{title}»")


def our_windows():
    return [w for w in Desktop(backend="win32").windows() if "Дожим 1." in w.window_text() and w.is_visible()]


def close_ours():
    for w in our_windows():
        w.post_message(0x0010)  # WM_CLOSE без ожидания: окно с работой сначала отменяет её
    time.sleep(3)


def installed():
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\*\shell\Dozhim.pack").Close()
        return True
    except OSError:
        return False


subprocess.run([window_exe, "menu", "install"], check=True, timeout=120)
assert installed(), "пункт меню не записался"
assert Path(os.environ["LOCALAPPDATA"], "Dozhim", "Dozhim.exe").is_file()

# три выделенных файла -> один архив
win = explorer(str(demo))
keyboard.send_keys("^a")
time.sleep(1)
context_menu("menu-upakovat.png")
click_item("Упаковать в Дожим (.dzh)")
arc = demo / "Документы.dzh"
wait("архив", arc.exists)
wait("окно упаковки", our_windows)
time.sleep(4)
shot("okno-gotovo.png")
close_ours()
win.close()
assert sorted(p.name for p in demo.glob("*.dzh")) == [arc.name], "должен быть ровно один архив"
listed = subprocess.run([console_exe, "list", arc], capture_output=True, check=True).stdout.decode("utf-8", "replace")
assert len(listed.strip().splitlines()) == 3, listed

# двойной щелчок по архиву -> окно с содержимым
win = explorer(f"/select,{arc}")
context_menu("menu-arhiv.png")
keyboard.send_keys("{ESC}")
time.sleep(1)
keyboard.send_keys("{ENTER}")
wait("окно архива", our_windows)
time.sleep(4)
shot("okno-arhiv.png")
close_ours()
win.set_focus()

# «распаковать в отдельную папку» -> те же байты
context_menu("menu-arhiv.png")
click_item("Дожим: распаковать в отдельную папку")
back = demo / "Документы"


def same():
    found = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in back.rglob("*") if p.is_file()}
    return found == want


wait("распакованные файлы бит в бит", same)
wait("окно распаковки", our_windows)
time.sleep(3)
shot("okno-raspakovano.png")
close_ours()
win.close()

# главное окно и полоса на большой работе
main = subprocess.Popen([window_exe])
wait("главное окно", our_windows)
time.sleep(3)
shot("okno-glavnoe.png")
close_ours()
main.wait(30)
big = Path("C:/proba/big")
big.mkdir()
for i in range(12):
    (big / f"{i}.log").write_text("\n".join(phrase(12) + str(rnd.random()) for _ in range(120000)), encoding="utf-8")
job = subprocess.Popen([window_exe, "pack", big])
wait("окно большой работы", our_windows)
time.sleep(8)
shot("okno-hod.png")
close_ours()  # закрытие во время работы отменяет её
wait("отмена", lambda: not list(Path("C:/proba").glob("big.dzh.part")), 180)
time.sleep(2)
close_ours()
job.wait(180)
assert not Path("C:/proba/big.dzh").exists(), "отменённая упаковка оставила архив"

subprocess.run([window_exe, "menu", "remove"], check=True, timeout=120)
assert not installed(), "пункт меню не убрался"
print("проводник пройден")
