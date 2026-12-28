#!/usr/bin/env python3
# kakao-tile — macOS 카카오톡 창을 한 모니터에 나란히 붙입니다.
#
# 친구 목록(메인) 창을 대상 모니터 맨 왼쪽에 두고, 열린 채팅창을 그 오른쪽에
# 차례로 붙입니다. 각 창은 모니터 폭의 약 1/4이며, 높이는 메뉴 막대 아래부터
# 화면(또는 Dock) 위까지 채웁니다. 채팅창이 적어도 가로로 늘리지 않습니다.
# 채팅창이 칸 수보다 많으면 가장 최근에 연 창만 칸에 두고, 나머지는 마지막
# 칸에 겹칩니다. 사진 보기·프로필 사진 창은 채팅창이 아니므로 옮기지 않습니다.
#
# 입력·클릭·메시지 발송은 하지 않으며, 다른 앱의 포커스를 빼앗거나
# 이전 앱으로 되돌리지 않습니다.
"""macOS KakaoTalk window tiler."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

APP_NAME = "mac-kakaotalk-tiler"
DEFAULT_DATA_DIR = Path.home() / ".config" / APP_NAME
DEFAULT_CONFIG_NAME = "config.json"

MAIN_NAMES = {"카카오톡", "KakaoTalk"}
# 이모티콘 팔레트·무제 팝업·설정 창은 채팅방이 아님.
IGNORE_NAMES = {
    "Window",
    "카카오이모티콘",
    "이모티콘",
    "설정",
    "Preferences",
    "Settings",
}
MIN_ROOM_W = 280
MIN_ROOM_H = 400
MIN_WINDOW = 80

# 이름이 비었거나 "missing value"인 창은 채팅방이 아닙니다.
NONAME = {"", "missing value"}

# 사진 보기 창 이름은 "보낸 사람, 2026. 12. 28." 형식이고,
# 프로필 사진 창은 "○○님의 프로필 사진"·"나의 프로필 사진",
# 파일 사진 보기 창은 "○○님의 사진"입니다.
PHOTO_VIEWER_DATE = re.compile(r",\s*\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\.?\s*$")

# 기본값. 파일·환경 변수·명령줄 인자로 덮어씁니다.
DEFAULTS: Dict[str, Any] = {
    "display": "",
    "list_width": 0,  # 0이면 사용 가능 폭의 1/4
    "margin_left": 24,
    "margin_right": 24,
    "max_chats": 3,
    "use_visible_frame": True,
    "menu_bar_height": 31,
    "verbose": False,
    "data_dir": "",
    "dry_run": False,
}

# 감시기의 주기 점검 때는 already tiled 로그를 남기지 않습니다.
QUIET = False

SNAPSHOT_MAX_AGE = 1.5
POS_TOL = 2
VERIFY_DELAYS = (0.05, 0.2, 0.4)

LIST_SCRIPT = r'''
tell application "System Events"
  if not (exists process "KakaoTalk") then return "NO_PROCESS"
  set out to ""
  tell process "KakaoTalk"
    repeat with w in windows
      try
        set wn to name of w
        set pos to position of w
        set sz to size of w
        set minz to false
        try
          set minz to value of attribute "AXMinimized" of w
        end try
        set out to out & wn & tab & (item 1 of pos as string) & tab & (item 2 of pos as string) & tab & (item 1 of sz as string) & tab & (item 2 of sz as string) & tab & (minz as string) & linefeed
      end try
    end repeat
  end tell
  return out
end tell
'''

# 단독 실행 등으로 스냅샷이 없을 때만 쓰는 예비 조회. 같은 값을 JXA 일괄 조회로 읽습니다.
LIST_JXA = r"""
function run() {
  var se = Application("System Events");
  var p = se.processes.whose({name: "KakaoTalk"});
  if (p.length === 0) return "NO_PROCESS";
  var ws = p[0].windows;
  var names = ws.name(), pos = [], siz = [], mins = [];
  try { pos = ws.position(); } catch (e) { pos = []; }
  try { siz = ws.size(); } catch (e) { siz = []; }
  try { mins = ws.attributes.byName("AXMinimized").value(); } catch (e) { mins = []; }
  var arr = [];
  for (var i = 0; i < names.length; i++) {
    var o = {n: names[i] === null ? "" : String(names[i])};
    if (pos[i] && siz[i]) { o.x = Math.round(pos[i][0]); o.y = Math.round(pos[i][1]); o.w = Math.round(siz[i][0]); o.h = Math.round(siz[i][1]); }
    o.m = mins[i] === true;
    arr.push(o);
  }
  return JSON.stringify(arr);
}
"""

SCREENS_SCRIPT = r'''
ObjC.import("AppKit");
var ss = $.NSScreen.screens;
var primary = ss.objectAtIndex(0);
var primaryMaxY = primary.frame.origin.y + primary.frame.size.height;
var main = $.NSScreen.mainScreen;
var out = [];
for (var i = 0; i < ss.count; i++) {
  var s = ss.objectAtIndex(i);
  var f = s.frame;
  var v = s.visibleFrame;
  var name = s.localizedName.js || ("Screen " + i);
  var axY = primaryMaxY - (f.origin.y + f.size.height);
  var axVisY = primaryMaxY - (v.origin.y + v.size.height);
  var isPrimary = (i === 0) ? 1 : 0;
  var isMain = 0;
  try {
    if (s.isEqual(main)) isMain = 1;
  } catch (e) {
    if (name === (main.localizedName.js || "") && f.origin.x === main.frame.origin.x) isMain = 1;
  }
  out.push([
    name,
    f.origin.x, f.origin.y, f.size.width, f.size.height,
    axY,
    v.origin.x, axVisY, v.size.width, v.size.height,
    isPrimary, isMain, i
  ].join("\t"));
}
out.join("\n");
'''


def is_photo_viewer_name(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    if PHOTO_VIEWER_DATE.search(name):
        return True
    if name.endswith("프로필 사진") or name.endswith("님의 사진") or name.endswith("'s photo"):
        return True
    return name in {"앨범", "Album"}


def is_chat_name(name: str) -> bool:
    name = (name or "").strip()
    if is_photo_viewer_name(name):
        return False
    return bool(name) and name not in NONAME and name not in MAIN_NAMES and name not in IGNORE_NAMES


def is_chat_window(win: Dict[str, Any]) -> bool:
    return is_chat_name(win["name"]) and win["w"] >= MIN_ROOM_W and win["h"] >= MIN_ROOM_H


def ts() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S KST")


def data_dir_from(cfg: Dict[str, Any]) -> Path:
    raw = (cfg.get("data_dir") or "").strip()
    if raw:
        return Path(raw).expanduser()
    env = os.environ.get("MAC_KAKAOTALK_TILER_DIR") or os.environ.get("KAKAO_TILE_DATA_DIR")
    if env:
        return Path(env).expanduser()
    return DEFAULT_DATA_DIR


def log_path(cfg: Dict[str, Any]) -> Path:
    return data_dir_from(cfg) / "kakao-tile.log"


def order_path(cfg: Dict[str, Any]) -> Path:
    return data_dir_from(cfg) / "tile-order.txt"


def pos_path(cfg: Dict[str, Any]) -> Path:
    return data_dir_from(cfg) / "left-position.txt"


def snapshot_path(cfg: Dict[str, Any]) -> Path:
    return data_dir_from(cfg) / "windows.json"


def log(cfg: Dict[str, Any], msg: str) -> None:
    line = f"{ts()} | {msg}\n"
    path = log_path(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf8") as f:
            f.write(line)
    except OSError:
        pass
    if not QUIET:
        print(line, end="")


def run_osa(script: str, timeout: int = 12, javascript: bool = False) -> Tuple[int, str, str]:
    cmd = ["/usr/bin/osascript"]
    if javascript:
        cmd += ["-l", "JavaScript"]
    cmd += ["-e", script]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def load_json_config(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: Dict[str, Any] = {}
    for key in DEFAULTS:
        if key in data:
            out[key] = data[key]
    return out


def apply_env(cfg: Dict[str, Any]) -> None:
    if os.environ.get("KAKAO_TILE_DISPLAY"):
        cfg["display"] = os.environ["KAKAO_TILE_DISPLAY"]
    if os.environ.get("KAKAO_TILE_LIST_WIDTH"):
        try:
            cfg["list_width"] = int(os.environ["KAKAO_TILE_LIST_WIDTH"])
        except ValueError:
            pass
    if os.environ.get("KAKAO_TILE_MAX_CHATS"):
        try:
            cfg["max_chats"] = int(os.environ["KAKAO_TILE_MAX_CHATS"])
        except ValueError:
            pass
    if os.environ.get("MAC_KAKAOTALK_TILER_DIR") or os.environ.get("KAKAO_TILE_DATA_DIR"):
        cfg["data_dir"] = os.environ.get("MAC_KAKAOTALK_TILER_DIR") or os.environ.get("KAKAO_TILE_DATA_DIR")


def default_config() -> Dict[str, Any]:
    cfg = dict(DEFAULTS)
    # 데이터 폴더의 config.json은 data_dir 기본값 기준으로 먼저 읽습니다.
    preview = dict(DEFAULTS)
    apply_env(preview)
    cfg.update(load_json_config(data_dir_from(preview) / DEFAULT_CONFIG_NAME))
    apply_env(cfg)
    return cfg


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="카카오톡 친구 목록과 채팅창을 모니터 왼쪽에 1/4 폭으로 나란히 정렬합니다.",
    )
    p.add_argument("--dry-run", action="store_true", help="창을 옮기지 않고 배치 계획만 출력합니다.")
    p.add_argument("--display", default=None, help="대상 모니터 이름(일부 일치). 생략하면 자동 감지합니다.")
    p.add_argument("--display-index", type=int, default=None, help="대상 모니터 번호(0부터, --list-displays 참고).")
    p.add_argument("--list-width", type=int, default=None, help="친구 목록 창 폭(포인트). 생략하면 사용 가능 폭의 1/4.")
    p.add_argument("--margin-left", type=int, default=None, help="왼쪽 여백(기본 24).")
    p.add_argument("--margin-right", type=int, default=None, help="오른쪽 여백(기본 24).")
    p.add_argument("--max-chats", type=int, default=None, help="나란히 붙일 채팅창 최대 개수(기본 3).")
    p.add_argument("--menu-bar-height", type=int, default=None, help="visibleFrame을 쓰지 않을 때 메뉴 막대 높이(기본 31).")
    p.add_argument("--no-visible-frame", action="store_true", help="Dock·메뉴 막대를 뺀 visibleFrame 대신 전체 화면에서 메뉴 막대만 뺍니다.")
    p.add_argument("--data-dir", default=None, help=f"설정·로그·순서 파일 폴더(기본 {DEFAULT_DATA_DIR}).")
    p.add_argument("--verbose", action="store_true", help="채팅방 이름을 로그에 남깁니다. 기본은 개수만 기록합니다.")
    p.add_argument("--list-displays", action="store_true", help="연결된 모니터 목록을 출력하고 종료합니다.")
    p.add_argument("--write-example-config", action="store_true", help="기본값으로 config.json 예시를 데이터 폴더에 씁니다.")
    return p


def parse_args(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    args = build_parser().parse_args(argv)
    cfg = default_config()
    if args.data_dir:
        cfg["data_dir"] = args.data_dir
        # data-dir를 바꾼 뒤 그곳의 config.json도 반영합니다.
        cfg.update(load_json_config(data_dir_from(cfg) / DEFAULT_CONFIG_NAME))
        apply_env(cfg)
        cfg["data_dir"] = args.data_dir
    if args.display is not None:
        cfg["display"] = args.display
    if args.list_width is not None:
        cfg["list_width"] = args.list_width
    if args.margin_left is not None:
        cfg["margin_left"] = args.margin_left
    if args.margin_right is not None:
        cfg["margin_right"] = args.margin_right
    if args.max_chats is not None:
        cfg["max_chats"] = args.max_chats
    if args.menu_bar_height is not None:
        cfg["menu_bar_height"] = args.menu_bar_height
    if args.no_visible_frame:
        cfg["use_visible_frame"] = False
    if args.verbose:
        cfg["verbose"] = True
    if args.dry_run:
        cfg["dry_run"] = True
    cfg["_display_index"] = args.display_index
    cfg["_list_displays"] = args.list_displays
    cfg["_write_example_config"] = args.write_example_config
    return cfg


def list_screens() -> Optional[List[Dict[str, Any]]]:
    try:
        code, out, err = run_osa(SCREENS_SCRIPT, timeout=8, javascript=True)
    except subprocess.TimeoutExpired:
        return None
    if code != 0:
        return None
    screens: List[Dict[str, Any]] = []
    for line in (out or "").splitlines():
        p = line.split("\t")
        if len(p) != 13:
            continue
        try:
            screens.append(
                dict(
                    name=p[0],
                    x=float(p[1]),
                    y=float(p[2]),
                    w=float(p[3]),
                    h=float(p[4]),
                    ax_y=float(p[5]),
                    vis_x=float(p[6]),
                    vis_y=float(p[7]),
                    vis_w=float(p[8]),
                    vis_h=float(p[9]),
                    is_primary=p[10] == "1",
                    is_main=p[11] == "1",
                    index=int(float(p[12])),
                )
            )
        except ValueError:
            continue
    return screens


def usable_rect(screen: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, int]:
    menu = int(cfg.get("menu_bar_height") or 31)
    use_vis = bool(cfg.get("use_visible_frame", True))
    if use_vis and screen["vis_h"] >= 200:
        top_inset = screen["vis_y"] - screen["ax_y"]
        if top_inset >= 16:
            return dict(
                x=int(round(screen["vis_x"])),
                y=int(round(screen["vis_y"])),
                w=int(round(screen["vis_w"])),
                h=int(round(screen["vis_h"])),
            )
    return dict(
        x=int(round(screen["x"])),
        y=int(round(screen["ax_y"])) + menu,
        w=int(round(screen["w"])),
        h=int(round(screen["h"])) - menu,
    )


def on_screen(win: Dict[str, Any], screen: Dict[str, Any], slack: int = 40) -> bool:
    mid = win["x"] + win["w"] / 2
    return (screen["x"] - slack) <= mid <= (screen["x"] + screen["w"] + slack)


def pick_screen(
    screens: List[Dict[str, Any]],
    cfg: Dict[str, Any],
    wins: Optional[List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    if not screens:
        return None
    idx = cfg.get("_display_index")
    if idx is not None:
        for s in screens:
            if s["index"] == idx:
                return s
        return None
    wanted = (cfg.get("display") or "").strip().lower()
    if wanted:
        matches = [s for s in screens if wanted in s["name"].lower()]
        return matches[0] if matches else None

    wins = wins or []
    mains = [w for w in wins if w["name"] in MAIN_NAMES]
    for w in mains:
        for s in screens:
            if on_screen(w, s):
                return s
    rooms = [w for w in wins if is_chat_window(w)]
    if rooms:
        counts: Dict[int, int] = {}
        by_index = {s["index"]: s for s in screens}
        for w in rooms:
            for s in screens:
                if on_screen(w, s):
                    counts[s["index"]] = counts.get(s["index"], 0) + 1
                    break
        if counts:
            best = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
            return by_index.get(best[0])
    for s in screens:
        if s.get("is_primary"):
            return s
    return screens[0]


def format_screen(s: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    u = usable_rect(s, cfg)
    flags = []
    if s.get("is_primary"):
        flags.append("주모니터")
    if s.get("is_main"):
        flags.append("현재 주화면")
    flag = f" ({', '.join(flags)})" if flags else ""
    return (
        f"[{s['index']}] {s['name']}{flag}  "
        f"frame={int(s['x'])},{int(s['ax_y'])} {int(s['w'])}x{int(s['h'])}  "
        f"usable={u['x']},{u['y']} {u['w']}x{u['h']}"
    )


def _records_to_wins(records: List[Any]) -> List[Dict[str, Any]]:
    """poller 기록(앞→뒤 순서)을 기존 목록 형식으로 바꿉니다. idx는 창 순번(1부터)."""
    wins: List[Dict[str, Any]] = []
    for i, rec in enumerate(records):
        if not isinstance(rec, dict):
            continue
        name = str(rec.get("n") or "").strip()
        if not name or name == "missing value":
            continue
        if "x" not in rec or "w" not in rec:
            continue
        try:
            x, y, w, h = int(rec["x"]), int(rec["y"]), int(rec["w"]), int(rec["h"])
        except (TypeError, ValueError):
            continue
        if rec.get("m") is True or w < MIN_WINDOW or h < MIN_WINDOW:
            continue
        wins.append(dict(name=name, x=x, y=y, w=w, h=h, idx=i + 1))
    return wins


def read_snapshot(
    cfg: Dict[str, Any],
    after: Optional[float] = None,
    max_age: float = SNAPSHOT_MAX_AGE,
) -> Optional[Dict[str, Any]]:
    """감시기가 적은 최신 창 목록. after(벽시계)보다 나중에 받은 값이어야 하고, 오래됐으면 None."""
    path = snapshot_path(cfg)
    try:
        data = json.loads(path.read_text(encoding="utf8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    t = float(data.get("t") or 0)
    if time.time() - t > max_age:
        return None
    if after is not None and t < after:
        return None
    return data


def _list_osa(cfg: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    code, out, err = run_osa(LIST_SCRIPT)
    if code != 0:
        return None
    if out == "NO_PROCESS":
        return []
    wins: List[Dict[str, Any]] = []
    for i, line in enumerate(out.splitlines()):
        p = line.split("\t")
        if len(p) < 6:
            continue
        name = (p[0] or "").strip()
        if not name or name == "missing value":
            continue
        try:
            x, y, w, h = int(float(p[1])), int(float(p[2])), int(float(p[3])), int(float(p[4]))
        except ValueError:
            continue
        minimized = p[5].lower() == "true"
        if minimized or w < MIN_WINDOW or h < MIN_WINDOW:
            continue
        wins.append(dict(name=name, x=x, y=y, w=w, h=h, idx=i + 1))
    return wins


def _list_direct(cfg: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    try:
        r = subprocess.run(
            ["/usr/bin/osascript", "-l", "JavaScript", "-e", LIST_JXA],
            capture_output=True,
            text=True,
            timeout=12,
        )
    except (OSError, subprocess.TimeoutExpired):
        return _list_osa(cfg)
    if r.returncode != 0:
        log(cfg, f"list err {(r.stderr or '').strip()[:200]}")
        return _list_osa(cfg)
    out = (r.stdout or "").strip()
    if out == "NO_PROCESS":
        return []
    try:
        records = json.loads(out)
    except Exception as e:
        log(cfg, f"list parse err {e}")
        return _list_osa(cfg)
    if not isinstance(records, list):
        return _list_osa(cfg)
    return _records_to_wins(records)


def list_kakao_windows(
    cfg: Optional[Dict[str, Any]] = None,
    after: Optional[float] = None,
    wait: float = 0.9,
) -> Optional[List[Dict[str, Any]]]:
    """카톡 창 목록(앞→뒤 순서). 상주 poller 스냅샷을 우선 쓰고, 없으면 한 번만 직접 조회합니다."""
    if cfg is None:
        cfg = default_config()
    deadline = time.perf_counter() + (wait if after is not None else 0)
    while True:
        snap = read_snapshot(cfg, after=after)
        if snap is not None:
            if snap.get("state") == "NO_PROCESS":
                return []
            recs = snap.get("wins")
            if isinstance(recs, list) and all(
                ("x" in r) or not str(r.get("n") or "").strip() for r in recs if isinstance(r, dict)
            ):
                return _records_to_wins(recs)
            break
        if after is None or time.perf_counter() >= deadline:
            break
        time.sleep(0.04)
    return _list_direct(cfg)


# AppleScript / System Events로 창마다 이름·위치·크기를 읽으면 목록 조회와 이동이 느립니다.
# 같은 접근성(AX) API를 파이썬 ctypes로 직접 부르면 창 조회·이동·검증이 훨씬 빠릅니다.
# 새 프로세스를 띄우지 않으므로 WindowServer 포트 누수 위험도 없습니다. 이름으로 창을 찾습니다.
_AX: Dict[str, Any] = {"ok": None}


def _ax_init(cfg: Optional[Dict[str, Any]] = None) -> bool:
    if _AX["ok"] is not None:
        return bool(_AX["ok"])
    try:
        import ctypes
        import ctypes.util

        cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
        axs = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        cf.CFBooleanGetValue.restype = ctypes.c_bool
        cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
        axs.AXUIElementCreateApplication.restype = ctypes.c_void_p
        axs.AXUIElementCreateApplication.argtypes = [ctypes.c_int]
        axs.AXUIElementCopyAttributeValue.restype = ctypes.c_int
        axs.AXUIElementCopyAttributeValue.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        axs.AXUIElementSetAttributeValue.restype = ctypes.c_int
        axs.AXUIElementSetAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        axs.AXValueGetValue.restype = ctypes.c_bool
        axs.AXValueGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        axs.AXValueCreate.restype = ctypes.c_void_p
        axs.AXValueCreate.argtypes = [ctypes.c_int, ctypes.c_void_p]
        axs.AXUIElementPerformAction.restype = ctypes.c_int
        axs.AXUIElementPerformAction.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        axs.AXUIElementSetMessagingTimeout.restype = ctypes.c_int
        axs.AXUIElementSetMessagingTimeout.argtypes = [ctypes.c_void_p, ctypes.c_float]

        class CGPoint(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

        class CGSize(ctypes.Structure):
            _fields_ = [("w", ctypes.c_double), ("h", ctypes.c_double)]

        _AX.update(ctypes=ctypes, cf=cf, axs=axs, CGPoint=CGPoint, CGSize=CGSize)
        _AX["ok"] = True
    except Exception as e:
        if cfg is not None:
            log(cfg, f"ax init fail {e}")
        _AX["ok"] = False
    return bool(_AX["ok"])


def _ax_str(s: str):
    return _AX["cf"].CFStringCreateWithCString(None, s.encode("utf8"), 0x08000100)


def _ax_attr(el, name: str):
    ctypes = _AX["ctypes"]
    out = ctypes.c_void_p()
    if _AX["axs"].AXUIElementCopyAttributeValue(el, _ax_str(name), ctypes.byref(out)) != 0:
        return None
    return out


def _ax_title(w) -> str:
    v = _ax_attr(w, "AXTitle")
    if not v:
        return ""
    buf = _AX["ctypes"].create_string_buffer(1024)
    if _AX["cf"].CFStringGetCString(v, buf, 1024, 0x08000100):
        return buf.value.decode("utf8", "replace")
    return ""


def _ax_windows(cfg: Optional[Dict[str, Any]] = None):
    """카톡 AX 창 목록(앞→뒤). 실패하면 None."""
    if not _ax_init(cfg):
        return None
    try:
        pid_txt = subprocess.run(
            ["/usr/bin/pgrep", "-x", "KakaoTalk"],
            capture_output=True,
            text=True,
            timeout=3,
        ).stdout.split()
        if not pid_txt:
            return []
        app = _AX["axs"].AXUIElementCreateApplication(int(pid_txt[0]))
        _AX["axs"].AXUIElementSetMessagingTimeout(app, 2.0)
        arr = _ax_attr(app, "AXWindows")
        if not arr:
            return []
        cf = _AX["cf"]
        return [cf.CFArrayGetValueAtIndex(arr, i) for i in range(cf.CFArrayGetCount(arr))]
    except Exception as e:
        if cfg is not None:
            log(cfg, f"ax windows fail {e}")
        return None


def _ax_find(wins, name: str):
    for w in wins:
        if _ax_title(w) == name:
            return w
    return None


def ax_list_windows(cfg: Optional[Dict[str, Any]] = None) -> Optional[List[Dict[str, Any]]]:
    """검증용 빠른 창 목록(AX 직접 조회). System Events와 같은 규칙으로 거릅니다. 실패하면 None."""
    wins = _ax_windows(cfg)
    if wins is None:
        return None
    ctypes = _AX["ctypes"]
    out: List[Dict[str, Any]] = []
    for i, el in enumerate(wins):
        name = _ax_title(el).strip()
        if not name or name == "missing value":
            continue
        pv = _ax_attr(el, "AXPosition")
        sv = _ax_attr(el, "AXSize")
        if not pv or not sv:
            continue
        p = _AX["CGPoint"]()
        s = _AX["CGSize"]()
        _AX["axs"].AXValueGetValue(pv, 1, ctypes.byref(p))
        _AX["axs"].AXValueGetValue(sv, 2, ctypes.byref(s))
        mv = _ax_attr(el, "AXMinimized")
        minimized = bool(mv) and bool(_AX["cf"].CFBooleanGetValue(mv))
        w, h = int(round(s.w)), int(round(s.h))
        if minimized or w < MIN_WINDOW or h < MIN_WINDOW:
            continue
        out.append(dict(name=name, x=int(round(p.x)), y=int(round(p.y)), w=w, h=h, idx=i + 1))
    return out


def set_windows_osa(actions: List[Tuple[str, int, int, int, int]]) -> Tuple[int, str, str]:
    """AX 직접 호출을 못 쓸 때만 쓰는 예비 경로(JXA, 이름으로 창을 찾음). 포커스는 건드리지 않습니다."""
    payload = [dict(n=a[0], x=int(a[1]), y=int(a[2]), w=int(a[3]), h=int(a[4])) for a in actions]
    script = r"""
function run(argv) {
  var acts = JSON.parse(argv[0]);
  var se = Application("System Events");
  var ps = se.processes.whose({name: "KakaoTalk"});
  if (ps.length === 0) return "NO_PROCESS";
  var p = ps[0];
  var report = [];
  for (var k = 0; k < acts.length; k++) {
    var a = acts[k];
    try {
      var w = p.windows.byName(a.n);
      w.position = [a.x, a.y];
      w.size = [a.w, a.h];
      report.push(a.n + "\tok");
    } catch (e) {
      report.push(a.n + "\tERR " + String(e).slice(0, 120));
    }
  }
  return report.join("\n");
}
"""
    r = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", script, json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        timeout=12,
    )
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def set_windows(
    actions: List[Tuple[str, int, int, int, int]],
    cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[int, str, str]:
    """창 위치·크기만 바꿉니다. 창을 앞으로 가져오거나 앱을 활성화하지 않고,
    이전 앱으로 포커스를 되돌리지도 않습니다."""
    wins = _ax_windows(cfg)
    if wins is None:
        return set_windows_osa(actions)
    if not wins:
        return 0, "NO_PROCESS", ""
    ctypes = _AX["ctypes"]
    report = []
    for act in actions:
        name, x, y, w, h = act[:5]
        el = _ax_find(wins, name)
        if el is None:
            report.append(f"{name}\tERR window not found")
            continue
        pt = _AX["CGPoint"](float(x), float(y))
        sz = _AX["CGSize"](float(w), float(h))
        e1 = _AX["axs"].AXUIElementSetAttributeValue(
            el, _ax_str("AXPosition"), _AX["axs"].AXValueCreate(1, ctypes.byref(pt))
        )
        e2 = _AX["axs"].AXUIElementSetAttributeValue(
            el, _ax_str("AXSize"), _AX["axs"].AXValueCreate(2, ctypes.byref(sz))
        )
        if e1 != 0 or e2 != 0:
            report.append(f"{name}\tERR ax {e1}/{e2}")
        else:
            report.append(f"{name}\tok")
    return 0, "\n".join(report), ""


def raise_windows(names_in_order: List[str], cfg: Optional[Dict[str, Any]] = None) -> None:
    """보이는 칸의 채팅창을 AXRaise로 같은 앱 안에서만 앞으로 올립니다.
    앱 활성화·클릭·입력은 하지 않습니다. 목록 순서대로 올리므로 마지막 이름이 맨 앞이 됩니다."""
    if not names_in_order:
        return
    wins = _ax_windows(cfg)
    if not wins:
        return
    done = []
    for name in names_in_order:
        el = _ax_find(wins, name)
        if el is None:
            continue
        e = _AX["axs"].AXUIElementPerformAction(el, _ax_str("AXRaise"))
        done.append(name if e == 0 else f"{name} ERR {e}")
    if cfg is None:
        return
    if cfg.get("verbose"):
        log(cfg, "raise visible: " + ", ".join(done))
    else:
        log(cfg, f"raise visible: {len(done)}")


def verify_list(cfg: Dict[str, Any], since: Optional[float] = None) -> Optional[List[Dict[str, Any]]]:
    wins = ax_list_windows(cfg)
    if wins is not None:
        return wins
    return list_kakao_windows(cfg, after=since)


def _frame_ok(cur: Dict[str, Any], x: int, y: int, w: int, h: int) -> bool:
    return (
        abs(cur["x"] - x) <= POS_TOL
        and abs(cur["y"] - y) <= POS_TOL
        and abs(cur["w"] - w) <= POS_TOL
        and abs(cur["h"] - h) <= POS_TOL
    )


def verify_and_retry(
    cfg: Dict[str, Any],
    actions: List[Tuple[str, int, int, int, int]],
    since: Optional[float] = None,
) -> None:
    """위치를 정한 직후 읽은 값이 아직 이동 중일 수 있습니다.
    잠시 뒤 실제 배치를 다시 읽어 계획과 다르면 다시 맞춥니다. 창을 앞으로 가져오거나 클릭하지 않습니다."""
    for attempt, wait in enumerate(VERIFY_DELAYS, 1):
        time.sleep(wait)
        wins = verify_list(cfg, since=since)
        since = time.time()
        if not wins:
            return
        cur: Dict[str, Dict[str, Any]] = {}
        for w in wins:
            cur.setdefault(w["name"], w)
        bad = []
        for name, x, y, w, h in actions:
            c = cur.get(name)
            if c is None:
                continue  # 그사이 닫힌 창
            if not _frame_ok(c, x, y, w, h):
                bad.append((name, x, y, w, h, c))
        if not bad:
            if attempt > 1:
                log(cfg, "verify ok after retry %d" % (attempt - 1))
            return
        if cfg.get("verbose"):
            log(
                cfg,
                "verify mismatch #%d: " % attempt
                + ", ".join(
                    "%s now %d,%d %dx%d want %d,%d %dx%d" % (n, c["x"], c["y"], c["w"], c["h"], x, y, w, h)
                    for n, x, y, w, h, c in bad
                ),
            )
        else:
            log(cfg, "verify mismatch #%d: %d" % (attempt, len(bad)))
        set_windows([(n, x, y, w, h) for n, x, y, w, h, c in bad], cfg)
    time.sleep(0.1)
    wins = verify_list(cfg, since=since) or []
    cur = {w["name"]: w for w in wins}
    left = []
    for n, x, y, w, h in actions:
        if n in cur and not _frame_ok(cur[n], x, y, w, h):
            if cfg.get("verbose"):
                left.append("%s %d,%d %dx%d" % (n, cur[n]["x"], cur[n]["y"], cur[n]["w"], cur[n]["h"]))
            else:
                left.append("chat")
    if left:
        if cfg.get("verbose"):
            log(cfg, "verify still off: " + ", ".join(left))
        else:
            log(cfg, "verify still off: %d" % len(left))


def load_order(cfg: Dict[str, Any]) -> List[str]:
    path = order_path(cfg)
    if not path.exists():
        return []
    try:
        return [ln.strip() for ln in path.read_text(encoding="utf8").splitlines() if ln.strip()]
    except OSError:
        return []


def save_order(cfg: Dict[str, Any], names: List[str]) -> None:
    path = order_path(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(names) + ("\n" if names else ""), encoding="utf8")
    except OSError:
        pass


def write_posfile(cfg: Dict[str, Any], x: int, y: int, w: int, h: int) -> None:
    path = pos_path(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{x},{y},{w},{h}\n", encoding="utf8")
    except OSError:
        pass


def resolve_order(rooms: List[Dict[str, Any]], cfg: Dict[str, Any]) -> List[str]:
    live = [w["name"] for w in rooms]
    live_set = set(live)
    prev = load_order(cfg)
    ordered = [n for n in prev if n in live_set]
    known = set(ordered)
    newcomers = [
        w["name"]
        for w in sorted(rooms, key=lambda r: (r["x"], r["name"]))
        if w["name"] not in known
    ]
    if not prev:
        ordered = [w["name"] for w in sorted(rooms, key=lambda r: (r["x"], r["name"]))]
    else:
        ordered.extend(newcomers)
    for n in live:
        if n not in ordered:
            ordered.append(n)
    return ordered


def top_chat_name(wins: List[Dict[str, Any]]) -> Optional[str]:
    """앞→뒤 순서 목록에서 맨 앞 채팅방 이름. 목록·사진 보기·팝업은 건너뜁니다."""
    for w in wins:
        if is_chat_name(w["name"]):
            return w["name"]
    return None


def front_is_photo(wins: List[Dict[str, Any]]) -> bool:
    return bool(wins) and is_photo_viewer_name(wins[0]["name"])


def promote_front_overflow(
    ordered: List[str],
    wins: List[Dict[str, Any]],
    max_chats: int,
) -> Tuple[List[str], Optional[str]]:
    """뒤에 깔린(overflow) 방을 다시 눌러 맨 앞으로 가져오면 그 방을 가장 최근 자리로 올립니다.
    이미 보이는 칸 안의 방이면 순서를 바꾸지 않습니다. 사진 보기 창이 맨 앞이면 판단하지 않습니다."""
    if len(ordered) <= max_chats or front_is_photo(wins):
        return ordered, None
    top = top_chat_name(wins)
    if not top or top not in ordered:
        return ordered, None
    if top in ordered[-max_chats:]:
        return ordered, None
    return [n for n in ordered if n != top] + [top], top


def split_widths(avail: int, n: int) -> List[int]:
    if n <= 0:
        return []
    if avail < n:
        return [max(1, avail // n)] * n
    base, rem = divmod(avail, n)
    return [base + (1 if i < rem else 0) for i in range(n)]


def names_for_log(cfg: Dict[str, Any], items: List[Any]) -> str:
    if not items:
        return "0"
    if not cfg.get("verbose"):
        return str(len(items))
    parts = []
    for it in items:
        if isinstance(it, dict):
            parts.append(it.get("name", ""))
        else:
            parts.append(str(it))
    return ", ".join(p for p in parts if p)


def write_example_config(cfg: Dict[str, Any]) -> int:
    path = data_dir_from(cfg) / DEFAULT_CONFIG_NAME
    example = {
        "display": "",
        "list_width": 0,
        "margin_left": 24,
        "margin_right": 24,
        "max_chats": 3,
        "use_visible_frame": True,
        "menu_bar_height": 31,
        "verbose": False,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(example, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"wrote {path}")
    return 0


def collect_windows(cfg: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """위치 판단은 AX 직접 조회를 우선합니다. poller 스냅샷은 조금 늦을 수 있습니다.
    다른 데스크톱에 있어 System Events가 창을 못 보는 경우(스냅샷이 빈 목록)에는 손대지 않습니다."""
    wins = ax_list_windows(cfg)
    snap = read_snapshot(cfg)
    if wins is not None and snap is not None and not snap.get("wins"):
        wins = []
    if wins is None:
        wins = list_kakao_windows(cfg)
    return wins


def tile(cfg: Optional[Dict[str, Any]] = None) -> int:
    if cfg is None:
        cfg = default_config()

    if cfg.get("_write_example_config"):
        return write_example_config(cfg)

    screens = list_screens()
    if not screens:
        log(cfg, "skip: could not read displays")
        return 2

    if cfg.get("_list_displays"):
        for s in screens:
            print(format_screen(s, cfg))
        return 0

    wins = collect_windows(cfg)
    if wins is None:
        log(cfg, "list err")
        return 2

    target = pick_screen(screens, cfg, wins)
    if not target:
        wanted = (cfg.get("display") or "").strip() or f"index={cfg.get('_display_index')}"
        log(cfg, f"skip: display not found ({wanted})")
        return 0

    if not wins:
        if not QUIET:
            log(cfg, "no KakaoTalk windows")
        return 0

    usable = usable_rect(target, cfg)
    left_m = int(cfg.get("margin_left") or 0)
    right_m = int(cfg.get("margin_right") or 0)
    inner_x = usable["x"] + left_m
    inner_right = usable["x"] + usable["w"] - right_m
    inner_w = inner_right - inner_x
    if inner_w < 200:
        inner_x = usable["x"]
        inner_right = usable["x"] + usable["w"]
        inner_w = usable["w"]

    list_w = int(cfg.get("list_width") or 0)
    if list_w <= 0:
        list_w = max(1, inner_w // 4)

    my, mh = usable["y"], usable["h"]
    if mh < 200:
        mh = max(200, int(round(target["h"])) - int(cfg.get("menu_bar_height") or 31))

    mains = [w for w in wins if w["name"] in MAIN_NAMES]
    rooms = [w for w in wins if is_chat_window(w) and on_screen(w, target)]
    off = [w for w in wins if is_chat_window(w) and not on_screen(w, target)]
    ignored = [w for w in wins if w["name"] not in MAIN_NAMES and not is_chat_window(w)]
    if ignored:
        log(cfg, "ignore non-chat: " + names_for_log(cfg, ignored))
    if off:
        log(cfg, "leave off-display rooms: " + names_for_log(cfg, off))

    prev_order = load_order(cfg)
    max_chats = int(cfg.get("max_chats") or 3)
    if max_chats < 1:
        max_chats = 1
    ordered_names = resolve_order(rooms, cfg)
    ordered_names, promoted = promote_front_overflow(ordered_names, wins, max_chats)
    if promoted:
        log(cfg, "promote re-clicked overflow room: " + names_for_log(cfg, [promoted]))
    rooms_by_name: Dict[str, List[Dict[str, Any]]] = {}
    for w in rooms:
        rooms_by_name.setdefault(w["name"], []).append(w)
    ordered: List[Dict[str, Any]] = []
    for n in ordered_names:
        lst = rooms_by_name.get(n) or []
        if lst:
            ordered.append(lst.pop(0))
    save_order(cfg, [w["name"] for w in ordered])
    write_posfile(cfg, inner_x, my, list_w, mh)

    actions: List[Tuple[str, int, int, int, int]] = []
    if mains:
        actions.append((mains[0]["name"], inner_x, my, list_w, mh))
    else:
        log(cfg, "main window not found")

    start_x = inner_x + list_w
    avail = inner_right - start_x
    slots = split_widths(avail, max_chats)
    visible_rooms = ordered
    overflow: List[Dict[str, Any]] = []
    if len(ordered) > max_chats:
        visible_rooms = ordered[-max_chats:]
        overflow = ordered[:-max_chats]
        log(
            cfg,
            f"more than {max_chats} chats ({len(ordered)}); "
            f"newest {max_chats} in slots, older overlap last slot: "
            + names_for_log(cfg, overflow),
        )

    last_slot_x = start_x + sum(slots[:-1]) if slots else start_x
    last_slot_w = slots[-1] if slots else avail
    # 넘치는 창은 먼저 옮겨 마지막 칸 뒤에 두고, 보이는 칸을 나중에 올려 가려지지 않게 합니다.
    for i, w in enumerate(overflow):
        ox = last_slot_x + 24 * (i + 1)
        max_x = inner_right - last_slot_w
        if ox > max_x:
            ox = max_x
        actions.append((w["name"], ox, my, last_slot_w, mh))

    x = start_x
    for w, wi in zip(visible_rooms, slots):
        actions.append((w["name"], x, my, wi, mh))
        x += wi

    if cfg.get("verbose"):
        plan = " | ".join(f"{n}={ax},{ay} {aw}x{ah}" for n, ax, ay, aw, ah in actions)
    else:
        plan = (
            f"display={target['name']} list={inner_x},{my} {list_w}x{mh} "
            f"chats={len(visible_rooms)} overflow={len(overflow)}"
        )

    if cfg.get("dry_run"):
        log(cfg, "dry-run " + plan)
        if cfg.get("verbose"):
            print(plan)
        else:
            for n, ax, ay, aw, ah in actions:
                kind = "list" if n in MAIN_NAMES else "chat"
                print(f"{kind}\t{ax},{ay}\t{aw}x{ah}")
        return 0

    current = {w["name"]: w for w in wins}
    pending = []
    for act in actions:
        name, ax, ay, aw, ah = act
        cur = current.get(name)
        if cur and cur["x"] == ax and cur["y"] == ay and cur["w"] == aw and cur["h"] == ah:
            continue
        pending.append(act)
    live_prev = set(prev_order)
    newcomers = [w["name"] for w in ordered if w["name"] not in live_prev] if prev_order else []
    # 새 창이 열렸거나 뒤에 깔린 방을 끌어올렸으면, 보이는 칸을 넘치는 창 위로 올려 가려지지 않게 합니다.
    need_raise = bool(promoted) or bool(newcomers)
    visible_names = [w["name"] for w in visible_rooms]

    if not pending:
        if not QUIET:
            log(cfg, "already tiled " + plan)
            print(plan)
        if need_raise:
            raise_windows(visible_names, cfg)
        return 0

    t0 = time.perf_counter()
    since = time.time()
    code, out, err = set_windows(pending, cfg)
    if code != 0:
        log(cfg, f"set failed {err} {out}")
        return 2
    ms = (time.perf_counter() - t0) * 1000
    log(cfg, "tiled in %.0fms " % ms + (out.replace("\n", " | ") if (out and cfg.get("verbose")) else plan))
    verify_and_retry(cfg, actions, since=since)
    if need_raise:
        raise_windows(visible_names, cfg)
    if not QUIET:
        print(out or plan) if cfg.get("verbose") else print(plan)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    cfg = parse_args(argv)
    try:
        return tile(cfg)
    except subprocess.TimeoutExpired:
        log(cfg, "timeout")
        return 2
    except Exception as e:
        log(cfg, f"exc {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
