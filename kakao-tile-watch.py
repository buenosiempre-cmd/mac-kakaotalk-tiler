#!/usr/bin/env python3
# kakao-tile-watch — 채팅방 창이 생기거나 닫히면 왼쪽부터 빈칸 없이 다시 붙입니다.
# 가벼운 창 이름 조회로만 변경을 보고, 바뀔 때만 kakao-tile.py를 실행합니다.
# 이모티콘·팝업은 무시합니다. 입력·클릭·발송은 하지 않습니다.
# 시작 시 현재 창 목록만 기억하고, 곧바로 재배치는 하지 않습니다.
from __future__ import annotations

import importlib.util
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional, Tuple

HERE = Path(__file__).resolve().parent
TILE = HERE / "kakao-tile.py"

spec = importlib.util.spec_from_file_location("kakao_tile", TILE)
if spec is None or spec.loader is None:
    sys.stderr.write(f"cannot load {TILE}\n")
    sys.exit(2)
tilemod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tilemod)
is_chat_name = tilemod.is_chat_name

NAMES_SCRIPT = r'''
tell application "System Events"
  if not (exists process "KakaoTalk") then return "NO_PROCESS"
  tell process "KakaoTalk"
    set out to ""
    repeat with w in (every window)
      try
        set n to name of w
        if n is not missing value then set out to out & (n as text) & linefeed
      end try
    end repeat
    return out
  end tell
end tell
'''


def watch_log_path(cfg) -> Path:
    return tilemod.data_dir_from(cfg) / "kakao-tile-watch.log"


def log(cfg, msg: str) -> None:
    line = f"{tilemod.ts()} {msg}\n"
    path = watch_log_path(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf8") as f:
            f.write(line)
    except OSError:
        pass


_errn = [0]


def run_osa(cfg, script: str, timeout: int = 3):
    r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0 and _errn[0] < 5:
        _errn[0] += 1
        log(cfg, f"osa err rc={r.returncode} {(r.stderr or '').strip()[:200]}")
    return r.returncode, (r.stdout or "").strip()


def display_present(cfg) -> bool:
    """지정한 모니터가 있을 때만 True. 자동 감지 모드에서는 모니터가 하나라도 있으면 True."""
    wanted = (cfg.get("display") or "").strip().lower()
    idx = cfg.get("_display_index")
    screens = tilemod.list_screens()
    if not screens:
        return False
    if idx is not None:
        return any(s["index"] == idx for s in screens)
    if wanted:
        return any(wanted in s["name"].lower() for s in screens)
    return True


def chat_signature(cfg) -> Optional[Tuple[str, ...]]:
    """채팅방 이름만의 정렬된 튜플. 목록·팝업은 빼서 이모티콘 창에 반응하지 않게 합니다."""
    try:
        code, out = run_osa(cfg, NAMES_SCRIPT, timeout=2)
    except subprocess.TimeoutExpired:
        log(cfg, "names poll timeout")
        return None
    if code != 0:
        return None
    if out == "NO_PROCESS":
        return ("__NO_PROCESS__",)
    names = []
    for line in out.splitlines():
        name = line.strip()
        if is_chat_name(name):
            names.append(name)
    return tuple(sorted(names))


def describe_change(cfg, prev, sig) -> str:
    before = set(prev) - {"__NO_PROCESS__"}
    after = set(sig) - {"__NO_PROCESS__"}
    closed = sorted(before - after)
    opened = sorted(after - before)
    if cfg.get("verbose"):
        return f"change opened={opened} closed={closed}"
    return f"change opened={len(opened)} closed={len(closed)}"


def run_tile(cfg) -> None:
    t0 = time.perf_counter()
    try:
        code = tilemod.tile(cfg)
        ms = (time.perf_counter() - t0) * 1000
        log(cfg, f"tile exit={code} {ms:.0f}ms (in-process)")
    except Exception as e:
        log(cfg, f"tile exc {e}")


def parse_watch_args(argv=None):
    sys_argv = list(argv) if argv is not None else sys.argv[1:]
    return tilemod.parse_args(sys_argv)


def main(argv=None) -> int:
    cfg = parse_watch_args(argv)
    if cfg.get("_list_displays") or cfg.get("_write_example_config"):
        return tilemod.tile(cfg)
    if cfg.get("dry_run"):
        return tilemod.tile(cfg)

    log(cfg, "tile-watch start (fast name poll)")
    prev = None
    for _ in range(5):
        prev = chat_signature(cfg)
        if prev is not None:
            break
        time.sleep(0.2)
    if cfg.get("verbose"):
        log(cfg, f"seed chats={list(prev) if prev and prev != ('__NO_PROCESS__',) else prev}")
    else:
        n = 0 if (not prev or prev == ("__NO_PROCESS__",)) else len(prev)
        log(cfg, f"seed chats={n}")

    missing_sleep = 0
    last_display = time.perf_counter()
    while True:
        loop_t = time.perf_counter()
        if missing_sleep > 0:
            time.sleep(0.8)
            if not display_present(cfg):
                continue
            missing_sleep = 0
            last_display = time.perf_counter()
        try:
            sig = chat_signature(cfg)
        except Exception as e:
            log(cfg, f"list exc {e}")
            time.sleep(0.3)
            continue
        if sig is None:
            # 조회 실패는 창이 닫힌 것으로 보지 않습니다.
            pass
        elif sig != prev:
            if prev is not None and sig is not None:
                log(cfg, describe_change(cfg, prev, sig))
                t_detect = time.perf_counter()
                run_tile(cfg)
                log(cfg, f"repack detect-to-done {(time.perf_counter() - t_detect) * 1000:.0f}ms")
            prev = sig
        # 모니터 확인은 10초마다만 해서 평소 CPU를 낮춥니다.
        if loop_t - last_display >= 10:
            last_display = loop_t
            if not display_present(cfg):
                missing_sleep = 1
                log(cfg, "target display missing, slowing poll")
        elapsed = time.perf_counter() - loop_t
        time.sleep(max(0.04, 0.18 - elapsed))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        try:
            cfg = parse_watch_args([])
        except SystemExit:
            cfg = tilemod.default_config()
        log(cfg, "tile-watch stop")
        sys.exit(0)
