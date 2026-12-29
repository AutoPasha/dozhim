#!/usr/bin/env python3
"""Окно «Дожима» и пункты в меню правой кнопки (Windows и Linux).

    gui.py                         главное окно
    gui.py pack что... 	           упаковать, с полосой выполнения
    gui.py unpack архив.dzh        распаковать рядом с архивом
    gui.py unpack-folder архив.dzh распаковать в отдельную папку
    gui.py test архив.dzh          проверить архив
    gui.py open архив.dzh          показать, что внутри
    gui.py menu install|remove     добавить в меню правой кнопки или убрать
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import dozhim as core

TITLE = f"Дожим {core.VERSION}"
QUIET_S = 2.0          # столько тишины — и все выделенные файлы собраны
WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"  # пунктов в меню Finder пока нет
WINDOWED = False       # True — запущена оконная сборка, без чёрной консоли


# ---------------------------------------------------------------- мелочи

def human(size):
    for unit in ("байт", "КБ", "МБ", "ГБ"):
        if size < 1024 or unit == "ГБ":
            return f"{size:.0f} {unit}" if unit == "байт" else f"{size:.1f} {unit}".replace(".", ",")
        size /= 1024


def free_name(path):
    """path, а если занят — «имя (2)»: окно ничего не переписывает."""
    stem, ext = (path.name[:-len(core.EXT)], core.EXT) if path.name.endswith(core.EXT) else (path.name, "")
    n = 1
    while os.path.lexists(path):
        n += 1
        path = path.with_name(f"{stem} ({n}){ext}")
    return path


def archive_name(inputs):
    """Один файл — по его имени, несколько — по имени папки, где они лежат."""
    first = Path(inputs[0]).resolve()
    one = len(inputs) == 1
    base = first if one else first.parent
    if not base.name:  # корень диска
        return free_name(base / f"архив{core.EXT}")
    return free_name((base.parent if one else base) / (base.name + core.EXT))


def separate_folder(arc):
    stem = arc.name[:-len(core.EXT)] if arc.name.lower().endswith(core.EXT) else arc.name + ".out"
    return free_name(arc.resolve().parent / stem)


def raw_size(inputs):
    total = 0
    for item in map(Path, inputs):
        if item.is_file():
            total += item.stat().st_size
            continue
        for root, _, names in os.walk(item):
            for n in names:
                p = Path(root, n)
                if p.is_file() and not p.is_symlink():
                    total += p.stat().st_size
    return total


def show_in_folder(path):
    if WINDOWS:
        subprocess.Popen(["explorer", "/select,", str(path)])
    elif MAC:
        subprocess.Popen(["open", "-R", str(path)])
    else:
        target = path if path.is_dir() else path.parent
        subprocess.Popen(["xdg-open", str(target)])


def collect_selection(paths):
    """Проводник запускает программу по разу на каждый выделенный файл.

    Первый запуск собирает пути остальных и получает весь список, остальные
    получают None и тихо выходят.
    """
    spool = Path(tempfile.gettempdir(), f"dozhim-menu-{os.getuid() if hasattr(os, 'getuid') else 0}")
    spool.mkdir(exist_ok=True)
    mine = spool / f"{os.getpid()}-{time.time_ns()}.sel"
    draft = mine.with_suffix(".tmp")
    draft.write_text(json.dumps([str(Path(p).resolve()) for p in paths]), encoding="utf-8")
    os.replace(draft, mine)
    with open(spool / "lock", "a+b") as lock:
        while mine.exists():
            if not try_lock(lock):
                time.sleep(0.2)
                continue
            if not mine.exists():
                break
            seen, since = set(), time.monotonic()
            while time.monotonic() - since < QUIET_S:
                now = set(spool.glob("*.sel"))
                if now != seen:
                    seen, since = now, time.monotonic()
                time.sleep(0.1)
            picked = []
            for f in sorted(seen):
                try:
                    if time.time() - f.stat().st_mtime < 120:  # старьё от упавшего запуска
                        picked += json.loads(f.read_text(encoding="utf-8"))
                    f.unlink()
                except OSError:
                    pass
            return sorted(set(picked))  # замок отпускается вместе с файлом
    return None


def try_lock(fh):
    try:
        if WINDOWS:
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- меню правой кнопки

WIN_CLASSES = r"Software\Classes"
WIN_PACK = [r"*\shell\Dozhim.pack", r"Directory\shell\Dozhim.pack"]
WIN_ARCHIVE = "Dozhim.Archive"
ARCHIVE_VERBS = [("unpack", "Дожим: распаковать здесь"),
                 ("unpack-folder", "Дожим: распаковать в отдельную папку"),
                 ("test", "Дожим: проверить архив")]
PACK_LABEL = "Упаковать в Дожим (.dzh)"


def own_copy():
    """Команда запуска из постоянного места: скачанный файл могут удалить."""
    if not getattr(sys, "frozen", False):
        return [sys.executable, str(Path(__file__).resolve())]
    if WINDOWS:
        home = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local", "Dozhim", "Dozhim.exe")
    else:
        home = data_home() / "dozhim" / "dozhim"
    home.parent.mkdir(parents=True, exist_ok=True)
    if not (home.exists() and os.path.samefile(sys.executable, home)):
        shutil.copy2(sys.executable, home)
        home.chmod(0o755)
    # под Linux файл один на консоль и окно: без слова gui «pack» отработал бы молча
    return [str(home)] if WINDOWS else [str(home), "gui"]


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def menu_installed():
    if WINDOWS:
        import winreg
        try:
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{WIN_CLASSES}\{WIN_PACK[0]}").Close()
            return True
        except OSError:
            return False
    return (data_home() / "applications/dozhim.desktop").exists()


def menu_install():
    if MAC:
        raise SystemExit("На macOS пунктов в меню правой кнопки пока нет")
    if WINDOWS:
        if getattr(sys, "frozen", False) and not WINDOWED:
            raise SystemExit("Меню правой кнопки ставит оконная программа Dozhim-windows.exe")
        windows_install(own_copy())
    else:
        linux_install(own_copy())


def windows_install(cmd):
    import winreg
    run = subprocess.list2cmdline(cmd)
    icon = f'"{cmd[0]}",0' if getattr(sys, "frozen", False) else ""

    def key(path, default=None, **values):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{WIN_CLASSES}\{path}") as k:
            if default is not None:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, default)
            for name, value in values.items():
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    for path in WIN_PACK:
        extra = {"AppliesTo": f"NOT System.FileExtension:={core.EXT}"} if path.startswith("*") else {}
        key(path, MUIVerb=PACK_LABEL, Icon=icon, MultiSelectModel="Player", **extra)
        key(rf"{path}\command", f'{run} pack --collect "%1"')
    key(core.EXT, WIN_ARCHIVE)
    key(WIN_ARCHIVE, "Архив «Дожим»")
    key(rf"{WIN_ARCHIVE}\DefaultIcon", icon)
    key(rf"{WIN_ARCHIVE}\shell", "open")
    key(rf"{WIN_ARCHIVE}\shell\open", "Открыть в Дожиме")
    key(rf"{WIN_ARCHIVE}\shell\open\command", f'{run} open "%1"')
    for verb, label in ARCHIVE_VERBS:
        key(rf"{WIN_ARCHIVE}\shell\{verb}", MUIVerb=label, Icon=icon)
        key(rf"{WIN_ARCHIVE}\shell\{verb}\command", f'{run} {verb} "%1"')
    refresh_shell()


def refresh_shell():
    import ctypes
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)


def windows_remove():
    import winreg

    def drop(path):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                children = [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
        except OSError:
            return
        for child in children:
            drop(rf"{path}\{child}")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)

    for path in [*WIN_PACK, WIN_ARCHIVE, core.EXT]:
        drop(rf"{WIN_CLASSES}\{path}")
    refresh_shell()


def linux_files(cmd):
    """Все файлы, из которых состоит меню: {путь: (текст, исполняемый)}."""
    data = data_home()
    quoted = " ".join('"' + c.replace("\\", "\\\\").replace('"', '\\"') + '"' for c in cmd)
    shell = " ".join("'" + c.replace("'", "'\\''") + "'" for c in cmd)
    files = {}
    verbs = [("pack", PACK_LABEL), *ARCHIVE_VERBS]
    for verb, label in verbs:
        only = "any" if verb == "pack" else "dzh"
        files[data / "nautilus/scripts" / label] = (f'#!/bin/sh\nexec {shell} {verb} "$@"\n', True)
        files[data / f"nemo/actions/dozhim-{verb}.nemo_action"] = (
            f"[Nemo Action]\nName={label}\nExec={quoted} {verb} %F\nSelection=notnone\n"
            f"Extensions={only};{'dir;' if verb == 'pack' else ''}\nQuote=double\n", False)
    kde = f"[Desktop Entry]\nType=Service\nMimeType=application/octet-stream;inode/directory;\nActions=pack;\n" \
          f"X-KDE-Priority=TopLevel\n\n[Desktop Action pack]\nName={PACK_LABEL}\nExec={quoted} pack %F\n"
    files[data / "kio/servicemenus/dozhim-pack.desktop"] = (kde, True)
    kde = "[Desktop Entry]\nType=Service\nMimeType=application/x-dozhim;\nActions=" \
          + "".join(f"{v};" for v, _ in ARCHIVE_VERBS) + "\nX-KDE-Priority=TopLevel\n" \
          + "".join(f"\n[Desktop Action {v}]\nName={l}\nExec={quoted} {v} %F\n" for v, l in ARCHIVE_VERBS)
    files[data / "kio/servicemenus/dozhim-archive.desktop"] = (kde, True)
    files[data / "applications/dozhim.desktop"] = (
        f"[Desktop Entry]\nType=Application\nName=Дожим\nComment=Архиватор\nExec={quoted} open %f\n"
        f"Icon=package-x-generic\nTerminal=false\nMimeType=application/x-dozhim;\nCategories=Utility;Archiving;\n", False)
    files[data / "mime/packages/dozhim.xml"] = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">\n'
        '  <mime-type type="application/x-dozhim">\n    <comment>Архив «Дожим»</comment>\n'
        '    <glob pattern="*.dzh"/>\n  </mime-type>\n</mime-info>\n', False)
    return files


def linux_refresh():
    data = data_home()
    for cmd in (["update-mime-database", data / "mime"], ["update-desktop-database", data / "applications"],
                ["xdg-mime", "default", "dozhim.desktop", "application/x-dozhim"]):
        if shutil.which(cmd[0]):
            subprocess.run(list(map(str, cmd)), check=False, capture_output=True)


def linux_install(cmd):
    for path, (text, executable) in linux_files(cmd).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if executable:
            path.chmod(0o755)
    linux_refresh()


def menu_remove():
    if WINDOWS:
        windows_remove()
        return
    for path in linux_files(["dozhim"]):
        path.unlink(missing_ok=True)
    linux_refresh()


# ---------------------------------------------------------------- окна

def new_window(title, width, height):
    import tkinter as tk
    if WINDOWS:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    root.title(title)
    if WINDOWS and getattr(sys, "frozen", False):
        root.iconbitmap(default=sys.executable)
    if not WINDOWS:
        from tkinter import ttk
        ttk.Style(root).theme_use("clam")
        ttk.Style(root).configure("TProgressbar", background="#2e9e4f")
        root.configure(background=ttk.Style(root).lookup("TFrame", "background"))
    scale = max(1.0, root.winfo_fpixels("1i") / 96)
    root.geometry(f"{int(width * scale)}x{int(height * scale)}")
    root.minsize(int(width * scale), int(height * scale))
    return root


class Cancelled(Exception):
    pass


def progress_window(action, inputs):
    """Окно одной работы: полоса, отмена, итог. action — pack, unpack, unpack-folder, test."""
    from tkinter import ttk
    inputs = [Path(p).resolve() for p in inputs]
    title = {"pack": "Упаковка", "test": "Проверка"}.get(action, "Распаковка")
    root = new_window(f"{title} — {TITLE}", 520, 250)
    box = ttk.Frame(root, padding=18)
    box.pack(fill="both", expand=True)
    what = inputs[0].name if len(inputs) == 1 else f"файлов и папок: {len(inputs)}"
    head = ttk.Label(box, text=f"{title}: {what}", font=("TkDefaultFont", 12, "bold"), wraplength=470)
    head.pack(anchor="w")
    bar = ttk.Progressbar(box, maximum=1000)
    bar.pack(fill="x", pady=(14, 6))
    note = ttk.Label(box, text="Готовлюсь…", wraplength=470, justify="left")
    note.pack(anchor="w", fill="x")
    buttons = ttk.Frame(box)
    buttons.pack(side="bottom", anchor="e")
    state = {"share": 0.0, "stop": False, "done": False, "ok": False, "text": "", "result": None}
    started = time.monotonic()

    def progress(share):
        if state["stop"]:
            raise Cancelled
        state["share"] = share

    def work():
        lines = []
        core.say = lambda *a: lines.append(" ".join(map(str, a)))
        try:
            if action == "pack":
                raw = raw_size(inputs)
                out = archive_name(inputs)
                code = core.pack(inputs, out, quiet=True, progress=progress)
                size = out.stat().st_size
                text = f"Было {human(raw)}, стало {human(size)}"
                if raw and size < raw:
                    text += f" — меньше на {int(100 - size * 100 / raw)} %"  # вниз: «на 100 %» не бывает
                text += f"\n{out.name}"
                state["result"] = out
            elif action == "test":
                problems, good, total = core.walk_archive(inputs[0], lambda *a: None, progress=progress)
                code, lines[:] = 1 if problems else 0, problems
                text = f"Цело файлов: {good} из {total}"
            else:
                arc = inputs[0]
                dest = separate_folder(arc) if action == "unpack-folder" else core.default_dest(arc)
                code = core.unpack(arc, dest, quiet=True, progress=progress)
                text = f"Распаковано в папку «{dest.name}»" + ("" if code else ", все файлы бит в бит")
                state["result"] = dest
            state["ok"] = not code
            state["text"] = "\n".join([text, *lines[:6]])
        except Cancelled:
            state["text"] = "Отменено, ничего лишнего не осталось."
        except (OSError, SystemExit, MemoryError, ValueError) as err:
            state["text"] = f"Не получилось: {err or type(err).__name__}"
        state["done"] = True

    def cancel():
        state["stop"] = True
        stop.config(state="disabled", text="Останавливаю…")

    def tick():
        secs = int(time.monotonic() - started)
        if not state["done"]:
            bar["value"] = state["share"] * 1000
            note.config(text=f"{state['share']:.0%} · прошло {secs // 60}:{secs % 60:02d}")
            root.after(150, tick)
            return
        stop.destroy()
        bar["value"] = 1000 if state["ok"] else state["share"] * 1000
        head.config(text="Готово" if state["ok"] else "Есть проблемы")
        note.config(text=state["text"])
        ttk.Button(buttons, text="Закрыть", command=root.destroy).pack(side="right")
        if state["result"] and state["result"].exists():
            ttk.Button(buttons, text="Показать в папке",
                       command=lambda: show_in_folder(state["result"])).pack(side="right", padx=8)

    stop = ttk.Button(buttons, text="Отмена", command=cancel)
    stop.pack(side="right")
    root.protocol("WM_DELETE_WINDOW", lambda: root.destroy() if state["done"] else cancel())
    worker = threading.Thread(target=work)
    worker.start()
    root.after(100, tick)
    root.mainloop()
    worker.join()
    return 0 if state["ok"] else 1


def spawn(*args):
    """Новая работа — отдельным окном, чтобы главное не замирало."""
    if getattr(sys, "frozen", False):
        head = [sys.executable] if WINDOWED else [sys.executable, "gui"]
    else:
        head = [sys.executable, str(Path(__file__).resolve())]
    subprocess.Popen([*head, *map(str, args)])


def archive_window(arc):
    """Что внутри архива и кнопки работы с ним."""
    from tkinter import messagebox, ttk
    arc = Path(arc).resolve()
    root = new_window(f"{arc.name} — {TITLE}", 640, 420)
    try:
        files = core.contents(arc)
    except (OSError, SystemExit, ValueError) as err:
        root.withdraw()
        messagebox.showerror(TITLE, str(err))
        root.destroy()
        return 1
    bar = ttk.Frame(root, padding=8)
    bar.pack(fill="x")
    for verb, label in (("unpack", "Распаковать здесь"), ("unpack-folder", "В отдельную папку"),
                        ("test", "Проверить")):
        ttk.Button(bar, text=label, command=lambda v=verb: spawn(v, arc)).pack(side="left", padx=(0, 8))
    total = sum(files.values())
    ttk.Label(root, padding=(8, 0, 8, 8),
              text=f"Файлов: {len(files)}, внутри {human(total)}, архив {human(arc.stat().st_size)}"
              ).pack(side="bottom", anchor="w")
    scroll = ttk.Scrollbar(root)
    scroll.pack(side="right", fill="y")
    table = ttk.Treeview(root, columns=("size",), yscrollcommand=scroll.set)
    table.heading("#0", text="Имя", anchor="w")
    table.heading("size", text="Размер", anchor="e")
    table.column("size", width=110, anchor="e", stretch=False)
    for name in sorted(files):
        table.insert("", "end", text=name, values=(human(files[name]),))
    table.pack(fill="both", expand=True, padx=(8, 0))
    scroll.config(command=table.yview)
    root.mainloop()
    return 0


def main_window():
    from tkinter import filedialog, messagebox, ttk
    root = new_window(TITLE, 420, 390)
    box = ttk.Frame(root, padding=22)
    box.pack(fill="both", expand=True)
    ttk.Label(box, text="Дожим", font=("TkDefaultFont", 20, "bold")).pack(anchor="w")
    ttk.Label(box, text="Архиватор. Возвращает файлы бит в бит.").pack(anchor="w", pady=(0, 14))
    types = [("Архивы Дожим", f"*{core.EXT}"), ("Все файлы", "*")]

    def pick_files():
        paths = filedialog.askopenfilenames(title="Что упаковать")
        if paths:
            spawn("pack", *paths)

    def pick_folder():
        path = filedialog.askdirectory(title="Какую папку упаковать")
        if path:
            spawn("pack", path)

    def pick_archive():
        path = filedialog.askopenfilename(title="Какой архив открыть", filetypes=types)
        if path:
            spawn("open", path)

    for label, action in (("Упаковать файлы…", pick_files), ("Упаковать папку…", pick_folder),
                          ("Открыть архив…", pick_archive)):
        ttk.Button(box, text=label, command=action).pack(fill="x", pady=3, ipady=4)
    if MAC:
        root.mainloop()
        return 0
    ttk.Separator(box).pack(fill="x", pady=14)
    status = ttk.Label(box, wraplength=370)
    status.pack(anchor="w")
    toggle = ttk.Button(box)
    toggle.pack(fill="x", pady=(6, 0), ipady=4)

    def refresh():
        on = menu_installed()
        status.config(text="Пункты «Дожима» есть в меню правой кнопки." if on else
                      "Добавьте «Дожим» в меню правой кнопки, чтобы паковать прямо из проводника.")
        toggle.config(text="Убрать из меню правой кнопки" if on else "Добавить в меню правой кнопки")

    def flip():
        try:
            menu_remove() if menu_installed() else menu_install()
        except (OSError, SystemExit) as err:
            messagebox.showerror(TITLE, str(err))
        refresh()

    toggle.config(command=flip)
    refresh()
    root.mainloop()
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        return main_window()
    cmd, rest = argv[0], argv[1:]
    if cmd == "menu" and rest in (["install"], ["remove"]):
        menu_install() if rest == ["install"] else menu_remove()
        core.say("меню правой кнопки: " + ("добавлено" if rest == ["install"] else "убрано"))
        return 0
    if cmd not in ("pack", "unpack", "unpack-folder", "test", "open"):
        # перетащили на значок
        cmd, rest = ("open" if len(argv) == 1 and argv[0].lower().endswith(core.EXT) else "pack"), argv
    if cmd == "pack" and rest[:1] == ["--collect"]:
        rest = collect_selection(rest[1:])
        if rest is None:
            return 0
    if not rest:
        return main_window()
    if cmd == "open":
        return archive_window(rest[0])
    if cmd == "pack":
        return progress_window(cmd, rest)
    for extra in rest[1:]:
        spawn(cmd, extra)
    return progress_window(cmd, rest[:1])


if __name__ == "__main__":
    WINDOWED = bool(getattr(sys, "frozen", False))
    sys.exit(main())
