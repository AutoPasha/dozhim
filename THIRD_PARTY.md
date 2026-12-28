# Чужой код в составе «Дожима»

Сам `dozhim.py` — под MIT (файл `LICENSE`). Он запускает отдельную программу
**precomp**, а xz и bz2 берёт из стандартной библиотеки Python.

В репозитории чужих исходников нет: `build.sh` скачивает precomp одной
закреплённой версии. В готовых сборках из раздела Releases precomp лежит
внутри файла, а его исходники той же версии приложены там же
(`precomp-source.tar.gz`), так что любую часть можно изменить и пересобрать
через `build.sh`. При сборке он меняет в giflib одно условие подключения
заголовков (иначе не собирается под macOS).

| часть | лицензия | где |
|---|---|---|
| [precomp-cpp](https://github.com/schnaader/precomp-cpp), © Christian Schneider | Apache 2.0 | сама программа |
| preflate, © Dirk Steinke | Apache 2.0 | внутри precomp |
| packJPG, packMP3, © Matthias Stirner, HTW Aalen | **LGPL 3.0 или новее** | внутри precomp |
| brunsli, brotli, © Google | MIT | внутри precomp |
| giflib, © Eric S. Raymond | MIT | внутри precomp |
| zlib, © Jean-loup Gailly и Mark Adler | zlib | внутри precomp |
| bzip2, © Julian Seward | BSD-подобная | внутри precomp и Python |
| liblzma (XZ Utils), © Lasse Collin | общественное достояние (с версии 5.6 — 0BSD) | внутри precomp и Python |
| mingw-std-threads | BSD 2-clause | только сборка под Windows с MinGW |
| Python и PyInstaller (только готовые сборки) | PSF; GPL с исключением для загрузчика | внутри готового файла |

Тексты лицензий лежат в исходниках precomp: `LICENSE` и `contrib/*/LICENSE`,
для packJPG и packMP3 — в заголовках `packjpg.cpp` и `packmp3.cpp`; полный
текст LGPL 3.0: https://www.gnu.org/licenses/lgpl-3.0.html

**Замечание про precomp.** При запуске он печатает «Free for non-commercial
use». Это строка из времён до открытия исходников: `LICENSE`, `README.md` и
`readme.txt` репозитория объявляют Apache 2.0. Если для вас это важно
(коммерческое использование) — уточните у автора precomp.
