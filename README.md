# mac-kakaotalk-tiler

macOS에서 카카오톡 친구 목록 창을 모니터 맨 왼쪽에, 열린 채팅창을 그 오른쪽에 차례로 붙입니다. 각 창은 모니터 폭의 약 1/4이고, 높이는 메뉴 막대 아래부터 화면 아래(Dock이 있으면 그 위)까지 채웁니다. 채팅창이 하나여도 가로로 넓히지 않습니다.

이 도구는 창의 위치와 크기만 바꿉니다. 메시지를 읽거나 보내거나, 입력·클릭을 대신하지 않습니다. 정렬하는 동안 카카오톡을 앞으로 가져오거나, 다른 앱의 포커스를 빼앗거나, 이전 앱으로 되돌리지 않습니다.

사진 확대 창과 프로필 사진 창은 채팅창이 아니므로 정렬하지 않고, 처음 열린 크기와 비율을 그대로 둡니다.

## 요구사항

- macOS
- 카카오톡 맥 앱
- Python 3 (macOS의 `/usr/bin/python3` 또는 Homebrew Python)
- **손쉬운 사용(접근성)** 권한. 창 위치를 읽거나 옮기려면 필요합니다.

추가로 설치할 pip 패키지는 없습니다. 창 조회·이동·검증과 감시는 Python `ctypes`로 macOS 손쉬운 사용(Accessibility), CoreGraphics, AppKit을 직접 호출합니다. 화면 기록 권한은 필요하지 않습니다. LaunchAgent처럼 백그라운드에서 CoreGraphics 창 이름이 비어도 PID와 손쉬운 사용 창 제목으로 창을 찾습니다.

## 설치

저장소를 받은 뒤 실행 권한만 주면 됩니다.

```bash
git clone https://github.com/buenosiempre-cmd/mac-kakaotalk-tiler.git
cd mac-kakaotalk-tiler
chmod +x kakao-tile.py kakao-tile-watch.py kakao-tile.sh kakao-tile-watch.sh
```

원한다면 원하는 폴더에 이 파일들을 복사해 써도 됩니다.

## 손쉬운 사용(접근성) 권한

1. **시스템 설정 > 개인정보 보호 및 보안 > 손쉬운 사용** 을 엽니다.
2. 이 스크립트를 실행할 앱을 켭니다.
   - 터미널에서 실행하면 **터미널**(또는 iTerm, Warp 등 실제로 쓰는 앱)
   - 단축어 앱으로 실행하면 **단축어**
   - Automator로 실행하면 **Automator** 또는 저장한 앱
   - 스트림덱으로 실행하면 스트림덱 앱
   - 로그인 항목(LaunchAgent)으로 실행하면 `/usr/bin/python3` 또는 실제로 쓰는 Python
3. 권한을 켠 뒤 한 번 다시 실행합니다.

처음 실행하면 macOS가 권한을 요청할 수 있습니다. 허용하지 않으면 창 목록을 읽지 못하거나 옮기지 못합니다.

## 실행 방법

먼저 모니터 이름을 확인할 수 있습니다.

```bash
python3 kakao-tile.py --list-displays
```

창을 옮기지 않고 배치 계획만 보려면:

```bash
python3 kakao-tile.py --dry-run
```

실제로 정렬하려면:

```bash
python3 kakao-tile.py
```

기본 동작은 다음과 같습니다.

- 대상 모니터는 **자동 감지**합니다. 카카오톡 친구 목록 창이 있는 모니터, 없으면 채팅창이 가장 많은 모니터, 그것도 없으면 주 모니터를 씁니다.
- 친구 목록 창은 왼쪽, 채팅창은 그 오른쪽에 최대 3칸입니다. **Slot 1**이 목록 바로 오른쪽(가장 최근 칸)이고, Slot 2, Slot 3이 이어집니다.
- 채팅창이 3개보다 적어도 폭을 늘리지 않고, 오른쪽은 비워 둡니다.
- 채팅창이 4개 이상이면 최근 3개만 칸에 두고, 나머지는 마지막 칸 뒤에 겹칩니다.
- 새로 연 채팅창은 Slot 1로 들어갑니다. 여러 창이 한꺼번에 열리면 앞에 있는(활성) 창이 Slot 1입니다.
- 뒤에 겹쳐 있던 채팅창을 다시 눌러 활성 창이 되면, 그 창을 Slot 1로 올립니다. 이미 보이는 칸 안에서 창을 오갈 때는 칸 순서를 바꾸지 않습니다.
- **항상 위**로 고정한 채팅창이 있어도, 활성 창은 `AXMainWindow`(없으면 `AXFocusedWindow`)로 판단합니다. 고정 창은 올릴 때 건너뛰어 다른 창의 앞뒤 순서를 가로채지 않게 합니다.
- 사진 보기 창(`보낸 사람, 2026. 12. 28.` 형식, `프로필 사진`, `님의 사진`, `'s photo`, `앨범`, `Album`)과 친구 목록 창은 채팅 칸으로 보지 않습니다.
- 다른 모니터에 있는 채팅창은 그대로 둡니다.

채팅창을 열거나 닫을 때마다 자동으로 다시 붙이려면 감시 스크립트를 켭니다. 시작 직후에는 재배치하지 않고, 이후 창 구성이 바뀔 때만 정렬합니다. 뒤에 깔린 채팅창이 활성 창이 되면 그때도 다시 붙입니다. 끝내려면 `Ctrl+C`를 누릅니다.

```bash
python3 kakao-tile-watch.py
```

감시 스크립트는 0.25초마다 Python에서 직접 창 목록과 활성 창을 읽습니다. 예전에 쓰던 JXA 상주 poller는 사용하지 않습니다.

## 단축키로 쓰는 법

### macOS 단축어

1. **단축어** 앱에서 새 단축어를 만듭니다.
2. **셸 스크립트 실행** 동작을 넣고 다음처럼 적습니다.

```bash
/usr/bin/python3 /PATH/TO/mac-kakaotalk-tiler/kakao-tile.py
```

3. 단축어 이름 옆 정보를 연 뒤, **키보드 단축키 추가**로 원하는 키를 지정합니다.
4. 손쉬운 사용에서 **단축어** 앱이 허용돼 있는지 확인합니다.

### Automator 빠른 동작

1. Automator에서 **빠른 동작**(또는 응용 프로그램)을 만듭니다.
2. **워크플로가 현재 받는 항목**: 입력 없음.
3. **셸 스크립트 실행**에 위와 같은 명령을 넣습니다.
4. 저장한 뒤 **시스템 설정 > 키보드 > 키보드 단축키 > 서비스**에서 단축키를 붙입니다.

### 스트림덱이 있는 경우

스트림덱 버튼에 시스템 명령 또는 스크립트 실행을 넣고, 위 `python3 .../kakao-tile.py` 경로를 지정하면 됩니다. 카카오톡을 여는 버튼이 있다면, 앱을 연 뒤 이 스크립트를 한 번 더 실행하도록 연결해도 됩니다.

### 로그인할 때부터 자동 정렬(선택)

채팅창이 열리고 닫힐 때마다 자동으로 맞추고 싶다면 `examples/com.example.kakao-tile-watch.plist`를 복사해 경로를 고친 뒤 `~/Library/LaunchAgents/`에 둡니다. 경로의 `YOUR_USERNAME`과 `/PATH/TO/...`를 본인 환경에 맞게 바꾼 다음:

```bash
mkdir -p ~/.config/mac-kakaotalk-tiler
cp examples/com.example.kakao-tile-watch.plist ~/Library/LaunchAgents/com.example.kakao-tile-watch.plist
# 파일을 열어 경로를 수정한 뒤
launchctl load ~/Library/LaunchAgents/com.example.kakao-tile-watch.plist
```

중지하려면 `launchctl unload`로 내립니다. 이 저장소는 launchd를 자동으로 설치하지 않습니다. LaunchAgent로 실행할 때도 손쉬운 사용 권한이 필요하며, 화면 기록 권한은 없어도 됩니다.

## 설정 바꾸는 법

우선순위는 **명령줄 인자 > 환경 변수 > 설정 파일 > 기본값**입니다.

설정 파일은 `~/.config/mac-kakaotalk-tiler/config.json`입니다. 예시는 `examples/config.example.json`에 있고, 아래처럼 만들어 둘 수도 있습니다.

```bash
python3 kakao-tile.py --write-example-config
```

자주 쓰는 인자:

| 인자 | 설명 |
| --- | --- |
| `--display "이름"` | 대상 모니터 이름(일부만 맞아도 됩니다). |
| `--display-index 0` | 대상 모니터 번호(`--list-displays`의 `[번호]`). |
| `--list-width 460` | 친구 목록 창 폭. 생략하면 사용 가능 폭의 약 1/4. |
| `--margin-left 24` / `--margin-right 24` | 좌우 여백. |
| `--max-chats 3` | 나란히 붙일 채팅창 최대 개수. |
| `--no-visible-frame` | Dock·메뉴 막대를 뺀 영역 대신, 화면 전체에서 메뉴 막대 높이만 뺍니다. |
| `--menu-bar-height 31` | `--no-visible-frame`일 때 쓸 메뉴 막대 높이. |
| `--data-dir 경로` | 설정·로그·창 순서 파일을 둘 폴더. |
| `--verbose` | 로그에 채팅방 이름을 남깁니다. 기본은 개수만 기록합니다. |
| `--dry-run` | 창을 옮기지 않고 계획만 출력합니다. |

환경 변수:

- `KAKAO_TILE_DISPLAY` — 모니터 이름
- `KAKAO_TILE_LIST_WIDTH` — 목록 창 폭
- `KAKAO_TILE_MAX_CHATS` — 채팅창 칸 수
- `MAC_KAKAOTALK_TILER_DIR` 또는 `KAKAO_TILE_DATA_DIR` — 데이터 폴더

가상 모니터처럼 시스템 `visibleFrame`이 메뉴 막대를 빼 주지 않으면 `--no-visible-frame`을 쓰십시오.

## 데이터 파일

실행 중 아래 파일이 `~/.config/mac-kakaotalk-tiler/`에 생길 수 있습니다.

- `config.json` — 사용자 설정
- `tile-order.txt` — 채팅창 순서. 첫 줄이 Slot 1(목록 바로 오른쪽)이고, 칸 수를 넘는 줄은 마지막 칸 뒤의 겹침 창입니다.
- `tile-order.format` — 순서 파일 형식 표시(`newest-first`). 예전 순서 파일은 한 번만 뒤집어 최근 창이 Slot 1이 되게 합니다.
- `left-position.txt` — 마지막 목록 창 위치
- `kakao-tile.log`, `kakao-tile-watch.log` — 실행 기록

`--verbose`를 켜면 로그에 채팅방 이름이 남을 수 있습니다. 이 파일들은 저장소에 올리지 마십시오.

## 라이선스

MIT License. 저작권자는 bueno입니다. 자세한 내용은 LICENSE 파일을 참고하세요.
