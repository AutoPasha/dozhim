#!/usr/bin/env python3
"""Честное сравнение dozhim с ZIP и 7z на любой папке с файлами.

    python3 bench/compare.py ПАПКА [--7z путь/к/7zz] [--types] [--json итог.json]

ZIP — deflate, уровень 9. 7z — `7zz a -mx=9`. Для каждого: размер архива,
время упаковки и распаковки, пик памяти (Linux, самый большой процесс), и
сверка SHA-256 всех распакованных файлов с исходными.
--types повторяет замер отдельно по видам файлов.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
KINDS = {
    "PDF": "pdf",
    "Word, Excel, PowerPoint (docx, xlsx, pptx)": "docx xlsx pptx xlsm docm pptm xlsb",
    "старый Office (doc, xls, ppt)": "doc xls ppt",
    "фото JPEG": "jpg jpeg",
    "картинки PNG и GIF": "png gif",
    "книги EPUB": "epub",
    "текст и разметка": "txt html htm xml csv json py log rtf ps",
}
MEASURE = ("import resource,subprocess,sys,time;t=time.time();"
           "c=subprocess.run(sys.argv[1:],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE);"
           "print(c.returncode,time.time()-t,resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)")
ZIP_PACK = """
import os,sys,zipfile
src,out=sys.argv[1:]
with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
    for root,_,names in os.walk(src):
        for n in sorted(names):
            p=os.path.join(root,n); z.write(p,os.path.relpath(p,os.path.dirname(src)))
"""


def run(cmd):
    out = subprocess.run([sys.executable, "-c", MEASURE, *map(str, cmd)],
                         capture_output=True, text=True, check=True).stdout.split()
    if out[0] != "0":
        raise SystemExit(f"команда не удалась ({out[0]}): {cmd}")
    return round(float(out[1]), 1), int(out[2]) // 1024


def digests(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def measure(src, sevenzip, tmp):
    want = {f"{src.name}/{k}": v for k, v in digests(src).items()}
    raw = sum(p.stat().st_size for p in src.rglob("*") if p.is_file())
    tool = [sys.executable, HERE / "dozhim.py"]
    cases = {
        "ZIP -9": ("a.zip", lambda a: [sys.executable, "-c", ZIP_PACK, src, a],
                   lambda a, d: [sys.executable, "-m", "zipfile", "-e", a, d]),
        "dozhim": ("a.dzh", lambda a: [*tool, "pack", src, "-o", a],
                   lambda a, d: [*tool, "unpack", a, "-o", d]),
    }
    if sevenzip:
        # -mmt=2: на всех ядрах 7z берёт больше 8 ГБ памяти и на обычной машине его убивает система
        cases["7z -mx=9"] = ("a.7z", lambda a: [sevenzip, "a", "-mx=9", "-mmt=2", a, src],
                             lambda a, d: [sevenzip, "x", a, f"-o{d}"])
    result = {"files": len(want), "raw": raw}
    for name, (arc_name, pack, unpack) in cases.items():
        arc, dest = tmp / arc_name, tmp / "out"
        pack_s, pack_mb = run(pack(arc))
        unpack_s, unpack_mb = run(unpack(arc, dest))
        got = digests(dest)
        bad = sum(1 for k, v in want.items() if got.get(k) != v)
        result[name] = dict(size=arc.stat().st_size, pack_s=pack_s, pack_mb=pack_mb,
                            unpack_s=unpack_s, unpack_mb=unpack_mb, mismatched=bad)
        print(f"  {name:9} {arc.stat().st_size:>12}  {arc.stat().st_size / raw:6.1%}  "
              f"упаковка {pack_s} с / {pack_mb} МБ, распаковка {unpack_s} с, "
              f"не сошлось файлов: {bad}", flush=True)
        shutil.rmtree(dest)
        arc.unlink()
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder", type=Path)
    p.add_argument("--7z", dest="sevenzip", default=shutil.which("7zz") or shutil.which("7z"))
    p.add_argument("--types", action="store_true")
    p.add_argument("--json", type=Path)
    args = p.parse_args()
    src = args.folder.resolve()
    results = {}
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as t:
        t = Path(t)
        print("всё вместе", flush=True)
        results["всё вместе"] = measure(src, args.sevenzip, t)
        if args.types:
            files = [f for f in src.rglob("*") if f.is_file()]
            for title, exts in KINDS.items():
                picked = [f for f in files if f.suffix.lower().lstrip(".") in exts.split()]
                if not picked:
                    continue
                part = t / "part"
                for f in picked:
                    to = part / f.relative_to(src)
                    to.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(f, to)
                print(f"{title}: {len(picked)} файлов", flush=True)
                results[title] = measure(part, args.sevenzip, t)
                shutil.rmtree(part)
    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
