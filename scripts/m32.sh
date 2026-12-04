#!/usr/bin/env bash
# 32 位 host 工具链（只给 gen_trace.sh 用）。source 它，然后调 m32_setup。
#
# 为什么要 32 位：DFG 是按 -target i386 生成的（指针 32 位，和 HyCUBE 的地址宽度一致），
# trace 必须来自同一份插桩 IR，所以插桩程序也得是 32 位的。
#
# 需要 host 上有：
#   libc6-dev-i386   32 位 libc 与 crt（/usr/lib32/crt1.o、gnu/stubs-32.h）——要 root 装
#   lib32stdc++6     32 位 libstdc++.so.6                                   ——要 root 装
#   lib32stdc++-N-dev 的头文件（bits/c++config.h 的 32 位版）——没装也行：这里用
#                    `apt-get download` 取 .deb、解到 build/sysroot32/，不需要 root。
# N = host g++ 的主版本。
m32_setup() {
  M32_GXX="${M32_GXX:-/usr/bin/g++}"
  M32_GCC="${M32_GCC:-/usr/bin/gcc}"
  local v s
  v="$("$M32_GXX" -dumpversion | cut -d. -f1)"
  [ -f /usr/lib32/crt1.o ] || { echo "缺 32 位 libc（装 libc6-dev-i386）" >&2; return 2; }
  [ -f /usr/lib32/libstdc++.so.6 ] || { echo "缺 32 位 libstdc++（装 lib32stdc++6）" >&2; return 2; }
  s=""
  if [ ! -d "/usr/include/x86_64-linux-gnu/c++/$v/32" ]; then
    s="$ROOT/build/sysroot32"
    if [ ! -d "$s/usr/include/x86_64-linux-gnu/c++/$v/32" ]; then
      echo "  取 lib32stdc++-$v-dev 的头文件 -> $s（不需要 root）"
      mkdir -p "$s/deb"
      ( cd "$s/deb" && apt-get download "lib32stdc++-$v-dev" >/dev/null 2>&1 \
          && for d in lib32stdc++-"$v"-dev_*.deb; do dpkg -x "$d" "$s"; done ) \
        || { echo "取不到 lib32stdc++-$v-dev（没网？手工装这个包也行）" >&2; return 2; }
    fi
  fi
  # -m32 时 gcc 去 /usr/include/i386-linux-gnu 找多架构头，而 libc6-dev-i386 把 32 位的
  # gnu/stubs-32.h 放在 x86_64-linux-gnu 下，所以显式加上。
  M32_INC="-isystem $s/usr/include/x86_64-linux-gnu/c++/$v/32 -isystem /usr/include/x86_64-linux-gnu"
  M32_LIBS="/usr/lib32/libstdc++.so.6 -lm"
  export M32_GXX M32_GCC M32_INC M32_LIBS
}
