#!/usr/bin/env python3
# kakao-tile-watch — 채팅방 창이 생기거나 닫히면 왼쪽부터 빈칸 없이 다시 붙입니다.
# Python ctypes로 손쉬운 사용·CoreGraphics·AppKit을 직접 조회하고, 바뀔 때만
# kakao-tile.py를 실행합니다. 뒤에 깔린 채팅창이 활성 창이 되면 보이는 칸으로 올립니다.
# 이모티콘·팝업·사진 보기 창은 무시합니다. 입력·클릭·발송은 하지 않습니다.
# 시작 시 현재 창 목록만 기억하고, 곧바로 재배치는 하지 않습니다.
from __future__ import annotations

import importlib.util
import sys
import time
from pathlib import Path
from typing import Optional, Set, Tuple

HERE = Path(__file__).resolve().parent
TILE = HERE / "kakao-tile.py"

spec = importlib.util.spec_from_file_location("kakao_tile", TILE)
if spec is None or spec.loader is None:
    sys.stderr.write(f"cannot load {TILE}\n")
    sys.exit(2)
tilemod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tilemod)
is_chat_name = tilemod.is_chat_name

# 창 이름 변화가 없어도 이 간격으로 실제 배치를 점검해 어긋난 창을 다시 맞춥니다.
PERIODIC_SEC = 15
POLL_SEC = 0.25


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


def display_present(cfg) -> bool:
    """지정한 모니터가 있을 때만 True. AppKit/CoreGraphics로 직접 확인합니다."""
    return tilemod.display_present(cfg)


def poll_state(cfg):
    try:
        return tilemod.poll_watch_state(cfg)
    except Exception as e:
        log(cfg, f"poll exc {e}")
        return None


def chat_signature(state) -> Optional[Tuple[str, ...]]:
    if state is None:
        return None
    if state.get("state") == "NO_PROCESS":
        return ("__NO_PROCESS__",)
    names = state.get("names")
    if names is None:
        return None
    return tuple(names)


def overflow_rooms(cfg, state=None) -> Set[str]:
    live = None
    if state and state.get("wins") is not None:
        live = [w["name"] for w in state["wins"] if is_chat_name(w.get("name") or "")]
    return tilemod.overflow_room_names(cfg, live)


def describe_change(cfg, prev, sig) -> str:
    before = set(prev) - {"__NO_PROCESS__"}
    after = set(sig) - {"__NO_PROCESS__"}
    closed = sorted(before - after)
    opened = sorted(after - before)
    if cfg.get("verbose"):
        return f"change opened={opened} closed={closed}"
    return f"change opened={len(opened)} closed={len(closed)}"


def run_tile(cfg, quiet: bool = False) -> None:
    t0 = time.perf_counter()
    prev_quiet = getattr(tilemod, "QUIET", False)
    try:
        tilemod.QUIET = quiet
        code = tilemod.tile(cfg)
        ms = (time.perf_counter() - t0) * 1000
        if not quiet:
            log(cfg, f"tile exit={code} {ms:.0f}ms (in-process)")
    except Exception as e:
        log(cfg, f"tile exc {e}")
    finally:
        tilemod.QUIET = prev_quiet


def parse_watch_args(argv=None):
    sys_argv = list(argv) if argv is not None else sys.argv[1:]
    return tilemod.parse_args(sys_argv)


def main(argv=None) -> int:
    cfg = parse_watch_args(argv)
    if cfg.get("_list_displays") or cfg.get("_write_example_config"):
        return tilemod.tile(cfg)
    if cfg.get("dry_run"):
        return tilemod.tile(cfg)

    log(cfg, "tile-watch start (python ax/cg poll)")
    prev = None
    seeded = False
    pending_promote = None
    for _ in range(5):
        state = poll_state(cfg)
        prev = chat_signature(state)
        if prev is not None:
            seeded = True
            break
        time.sleep(0.2)
    if cfg.get("verbose"):
        log(cfg, f"seed chats={list(prev) if prev and prev != ('__NO_PROCESS__',) else prev}")
    else:
        n = 0 if (not prev or prev == ("__NO_PROCESS__",)) else len(prev)
        log(cfg, f"seed chats={n}")

    missing_sleep = 0
    last_display = time.perf_counter()
    last_periodic = time.perf_counter()
    while True:
        loop_t = time.perf_counter()
        if missing_sleep > 0:
            time.sleep(0.8)
            if not display_present(cfg):
                continue
            missing_sleep = 0
            last_display = time.perf_counter()
        try:
            state = poll_state(cfg)
            sig = chat_signature(state)
        except Exception as e:
            log(cfg, f"list exc {e}")
            time.sleep(0.3)
            continue
        if sig is None:
            # 조회 실패는 창이 닫힌 것으로 보지 않습니다.
            pass
        elif sig != prev:
            if seeded and prev is not None and sig is not None:
                log(cfg, describe_change(cfg, prev, sig))
                t_detect = time.perf_counter()
                run_tile(cfg)
                log(cfg, f"repack detect-to-done {(time.perf_counter() - t_detect) * 1000:.0f}ms")
            prev = sig
            pending_promote = None
            seeded = True

        # 활성 채팅창이 overflow이면, 이름이 방금 바뀌지 않았어도 한 번 올립니다.
        # 항상 위 고정 창이 AXWindows 맨 앞에 있어도 AXMainWindow로 재클릭을 봅니다.
        active = None if not state else state.get("active")
        overflow = overflow_rooms(cfg, state) if state else set()
        if active and active in overflow:
            if pending_promote != active:
                if seeded:
                    if cfg.get("verbose"):
                        log(cfg, f"reclick overflow room={active}")
                    else:
                        log(cfg, "reclick overflow room")
                    t_detect = time.perf_counter()
                    run_tile(cfg)
                    log(cfg, f"reclick detect-to-done {(time.perf_counter() - t_detect) * 1000:.0f}ms")
                pending_promote = active
        else:
            pending_promote = None

        if loop_t - last_periodic >= PERIODIC_SEC:
            last_periodic = loop_t
            try:
                run_tile(cfg, quiet=True)
            except Exception as e:
                log(cfg, f"periodic exc {e}")
        if loop_t - last_display >= 10:
            last_display = loop_t
            if not display_present(cfg):
                missing_sleep = 1
                log(cfg, "target display missing, slowing poll")
        elapsed = time.perf_counter() - loop_t
        time.sleep(max(0.05, POLL_SEC - elapsed))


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
