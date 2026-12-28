#!/bin/sh
# Собирает precomp (сторонняя программа дожатия) нужной версии в bin/.
# Нужны git, компилятор C++ и cmake (если cmake нет: pip install cmake).
set -eu
cd "$(dirname "$0")"
COMMIT=a11b077425fb6f6c22fc39c3265a2c1af7333665

if [ ! -d .build/precomp/.git ]; then
  git init -q .build/precomp
  git -C .build/precomp remote add origin https://github.com/schnaader/precomp-cpp.git
fi
git -C .build/precomp fetch -q --depth 1 origin "$COMMIT"
git -C .build/precomp checkout -q "$COMMIT"

# Под Mac: giflib подключает unistd.h только под Linux, а precomp узнаёт Unix
# по __unix, который компилятор Apple не объявляет.
for f in .build/precomp/contrib/giflib/dgif_lib_gcc.c .build/precomp/contrib/giflib/egif_lib_gcc.c; do
  sed -i.bak 's/^\( *\)#ifndef __linux/\1#if !defined(__linux) \&\& !defined(__APPLE__)/' "$f"
  rm "$f.bak"
done
MACFLAGS=
if [ "$(uname)" = Darwin ]; then MACFLAGS=-D__unix; fi

cmake -S .build/precomp -B .build/out -DCMAKE_BUILD_TYPE=Release -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
  -DCMAKE_C_FLAGS="$MACFLAGS" -DCMAKE_CXX_FLAGS="$MACFLAGS"
cmake --build .build/out --config Release -j 4

mkdir -p bin
if [ -f .build/out/Release/precomp.exe ]; then
  cp .build/out/Release/precomp.exe bin/
else
  cp .build/out/precomp bin/
fi
echo "готово: bin/"
