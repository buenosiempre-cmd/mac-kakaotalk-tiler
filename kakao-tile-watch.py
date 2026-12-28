#!/usr/bin/env python3
# kakao-tile-watch — 채팅방 창이 생기거나 닫히면 왼쪽부터 빈칸 없이 다시 붙입니다.
# 가벼운 창 이름 조회로만 변경을 보고, 바뀔 때만 kakao-tile.py를 실행합니다.
# 뒤에 깔린 채팅창을 다시 눌러 앞으로 가져오면 보이는 칸으로 올립니다.
# 이모티콘·팝업·사진 보기 창은 무시합니다. 입력·클릭·발송은 하지 않습니다.
# 시작 시 현재 창 목록만 기억하고, 곧바로 재배치는 하지 않습니다.
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

HERE = Path(__file__).resolve().parent
TILE = HERE / "kakao-tile.py"
POLLER = HERE / "kakao-names-poller.js"

spec = importlib.util.spec_from_file_location("kakao_tile", TILE)
if spec is None or spec.loader is None:
    sys.stderr.write(f"cannot load {TILE}\n")
    sys.exit(2)
tilemod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tilemod)
is_chat_name = tilemod.is_chat_name
is_photo_viewer_name = tilemod.is_photo_viewer_name

# 창 이름 변화가 없어도 이 간격으로 실제 배치를 점검해 어긋난 창을 다시 맞춥니다.
PERIODIC_SEC = 15

# 0.18초마다 osascript를 새로 띄우면 매번 WindowServer 연결이 생기고
# 포트가 새어 로그인 세션이 끝날 수 있습니다.
# 그래서 이름 조회는 오래 떠 있는 JXA 프로세스 하나(kakao-names-poller.js)가 하고
# 여기서는 그 출력만 읽습니다.
_poll: Dict[str, Any] = {
    "proc": None,
    "line": None,
    "t": 0.0,
    "wall": 0.0,
    "wins": None,
    "state": None,
    "starts": 0,
    "last_start": 0.0,
    "started_at": 0.0,
    "fails": 0,
    "next_ok": 0.0,
    "display": True,
}
_poll_lock = threading.Lock()
_snap_n = [0]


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
    """상주 헬퍼가 보내는 모니터 유무를 읽습니다. 모르면 한 번만 직접 확인합니다."""
    if _poll.get("proc") is not None and _poll["proc"].poll() is None:
        return bool(_poll.get("display", True))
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


def _write_snapshot(cfg) -> None:
    """정렬 스크립트가 osascript 없이 창 목록(앞→뒤 순서·위치·크기)을 읽도록 파일로 남깁니다."""
    try:
        with _poll_lock:
            data = {"t": _poll["wall"], "state": _poll["state"], "wins": _poll["wins"]}
        if data["wins"] is None:
            return
        path = tilemod.snapshot_path(cfg)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        tmp.replace(path)
    except Exception as e:
        if _snap_n[0] < 3:
            _snap_n[0] += 1
            log(cfg, f"snapshot write fail {e}")


def _poll_reader(proc, cfg) -> None:
    for raw in proc.stdout:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("D "):
            _poll["display"] = line[2:].strip() != "0"
            continue
        with _poll_lock:
            _poll["line"] = line
            _poll["t"] = time.perf_counter()
            _poll["wall"] = time.time()
            if line.startswith("W "):
                try:
                    _poll["wins"] = json.loads(line[2:])
                    _poll["state"] = "ok"
                except Exception:
                    _poll["wins"] = None
            elif line.startswith("N "):
                try:
                    _poll["wins"] = [{"n": n} for n in json.loads(line[2:])]
                    _poll["state"] = "ok"
                except Exception:
                    _poll["wins"] = None
            elif line == "NO_PROCESS":
                _poll["wins"] = []
                _poll["state"] = "NO_PROCESS"
        if line.startswith("W ") or line.startswith("N ") or line == "NO_PROCESS":
            _write_snapshot(cfg)


def _note_poller_exit(cfg) -> None:
    """헬퍼가 끝났을 때 한 번만 부릅니다. 60초 넘게 살았으면 정상, 아니면 연속 실패로 셉니다."""
    now = time.perf_counter()
    lived = now - _poll["started_at"]
    if lived >= 60:
        _poll["fails"] = 0
    else:
        _poll["fails"] += 1
    f = _poll["fails"]
    # 첫 실패는 5초 뒤, 연속 2번째부터는 30초, 이후 두 배씩 늘려 최대 5분
    delay = 5 if f <= 1 else min(300, 30 * 2 ** (f - 2))
    _poll["next_ok"] = now + delay
    log(cfg, f"poller exit lived={lived:.0f}s fails={f} next_restart_in={delay}s")
    _poll["proc"] = None


def _poller_env(cfg) -> Dict[str, str]:
    env = os.environ.copy()
    wanted = (cfg.get("display") or "").strip()
    idx = cfg.get("_display_index")
    if wanted:
        env["KAKAO_TILE_DISPLAY"] = wanted
    else:
        env.pop("KAKAO_TILE_DISPLAY", None)
    if idx is not None:
        env["KAKAO_TILE_DISPLAY_INDEX"] = str(idx)
    else:
        env.pop("KAKAO_TILE_DISPLAY_INDEX", None)
    return env


def _ensure_poller(cfg) -> bool:
    p = _poll["proc"]
    if p is not None:
        if p.poll() is None:
            return True
        _note_poller_exit(cfg)
    now = time.perf_counter()
    if now < _poll["next_ok"]:
        return False
    if not POLLER.is_file():
        log(cfg, f"poller missing {POLLER}")
        _poll["next_ok"] = now + 30
        return False
    try:
        p = subprocess.Popen(
            ["/usr/bin/osascript", "-l", "JavaScript", str(POLLER)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            env=_poller_env(cfg),
        )
    except Exception as e:
        log(cfg, f"poller start fail {e}")
        _poll["fails"] += 1
        _poll["next_ok"] = now + min(300, 30 * 2 ** max(0, _poll["fails"] - 1))
        return False
    _poll["proc"] = p
    _poll["starts"] += 1
    _poll["started_at"] = now
    _poll["next_ok"] = 0.0
    with _poll_lock:
        _poll["line"] = None
    threading.Thread(target=_poll_reader, args=(p, cfg), daemon=True).start()
    log(cfg, f"poller start #{_poll['starts']} pid={p.pid}")
    return True


def _signature_from_names(names) -> Tuple[str, ...]:
    out = []
    for n in names:
        name = (n or "").strip() if isinstance(n, str) else ""
        if is_chat_name(name):
            out.append(name)
    return tuple(sorted(out))


def chat_signature(cfg) -> Optional[Tuple[str, ...]]:
    """채팅방 이름만의 정렬된 튜플. 목록·팝업·사진 보기 창은 빼서 반응하지 않게 합니다."""
    _ensure_poller(cfg)
    with _poll_lock:
        line, t = _poll["line"], _poll["t"]
    if line is None or time.perf_counter() - t > 3:
        p = _poll["proc"]
        # 첫 줄을 한 번도 못 받은 채 멈춘 poller도 다시 띄웁니다(시작 후 10초 넘게 출력 없음).
        silent_start = line is None and time.perf_counter() - _poll["started_at"] > 10
        if (line is not None or silent_start) and p is not None and p.poll() is None:
            log(cfg, "poller stale, restarting" + (" (no output since start)" if silent_start else ""))
            try:
                p.kill()
            except Exception:
                pass
        return None
    if line == "NO_PROCESS":
        return ("__NO_PROCESS__",)
    if line.startswith("N "):
        try:
            return _signature_from_names(json.loads(line[2:]))
        except Exception:
            return None
    if line.startswith("W "):
        with _poll_lock:
            wins = _poll["wins"]
        if wins is None:
            return None
        return _signature_from_names([r.get("n") for r in wins if isinstance(r, dict)])
    return None


def _fresh_wins() -> Optional[List[Any]]:
    with _poll_lock:
        wins, t, state = _poll["wins"], _poll["t"], _poll["state"]
    if wins is None or state == "NO_PROCESS" or time.perf_counter() - t > 3:
        return None
    return wins


def front_chat() -> Optional[str]:
    """맨 앞 카톡 창부터 보아 처음 나오는 채팅방 이름. 사진 보기 창이 맨 앞이면 None(판단 보류)."""
    wins = _fresh_wins()
    if not wins:
        return None
    for r in wins:
        name = str((r.get("n") if isinstance(r, dict) else "") or "").strip()
        if not name or name == "missing value":
            continue
        if isinstance(r, dict) and r.get("m") is True:
            continue
        if is_photo_viewer_name(name):
            return None
        if is_chat_name(name):
            return name
    return None


def overflow_rooms(cfg) -> Set[str]:
    """tile-order 기준 보이는 칸 밖(뒤에 깔린) 방 이름 집합."""
    try:
        order = [
            ln.strip()
            for ln in tilemod.order_path(cfg).read_text(encoding="utf8").splitlines()
            if ln.strip()
        ]
    except Exception:
        return set()
    wins = _fresh_wins() or []
    live = {str(r.get("n") or "").strip() for r in wins if isinstance(r, dict)}
    order = [n for n in order if n in live]
    max_chats = int(cfg.get("max_chats") or 3)
    if max_chats < 1:
        max_chats = 1
    if len(order) <= max_chats:
        return set()
    return set(order[:-max_chats])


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

    log(cfg, "tile-watch start (resident poller)")
    prev = None
    prev_top = None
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
        # 뒤에 깔린 방을 다시 누르면 창 이름 집합은 그대로지만 그 방이 맨 앞으로 옵니다.
        # 맨 앞 채팅방이 바뀌었고 그 방이 뒤에 깔린 방이면 바로 다시 정렬해 보이는 칸으로 올립니다.
        # 보이는 칸 안에서 옮겨 다니는 경우에는 맨 앞 방이 보이는 칸이라 순서를 바꾸지 않습니다.
        try:
            top = front_chat()
        except Exception as e:
            top = None
            log(cfg, f"front exc {e}")
        if top is not None and top != prev_top:
            if prev_top is not None and sig is not None and sig == prev and top in overflow_rooms(cfg):
                if cfg.get("verbose"):
                    log(cfg, f"reclick overflow room={top}")
                else:
                    log(cfg, "reclick overflow room")
                t_detect = time.perf_counter()
                run_tile(cfg)
                log(cfg, f"reclick detect-to-done {(time.perf_counter() - t_detect) * 1000:.0f}ms")
            prev_top = top
        elif top is not None:
            prev_top = top

        # 주기 점검: poller가 옛 창 목록을 계속 내보내면(출력은 있으니 stale로 안 잡힘) 새 창을 놓칩니다.
        # 또 배치 직후 창이 칸을 벗어나도 이름 변화가 없으면 그대로 남습니다.
        # 그래서 이름 변화와 상관없이 PERIODIC_SEC마다 실제 창 위치·크기를 보고 다시 맞춥니다.
        if loop_t - last_periodic >= PERIODIC_SEC:
            last_periodic = loop_t
            try:
                run_tile(cfg, quiet=True)
            except Exception as e:
                log(cfg, f"periodic exc {e}")
        # 모니터 확인은 10초마다만 해서 평소 CPU를 낮춥니다.
        if loop_t - last_display >= 10:
            last_display = loop_t
            if not display_present(cfg):
                missing_sleep = 1
                log(cfg, "target display missing, slowing poll")
        elapsed = time.perf_counter() - loop_t
        time.sleep(max(0.05, 0.2 - elapsed))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        try:
            cfg = parse_watch_args([])
        except SystemExit:
            cfg = tilemod.default_config()
        log(cfg, "tile-watch stop")
        p = _poll.get("proc")
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass
        sys.exit(0)
