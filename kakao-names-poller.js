ObjC.import('Foundation');
ObjC.import('AppKit');
// 상주 헬퍼: 카톡 창 목록을 0.25초마다 읽고, 대상 모니터 유무는 10초마다 확인합니다.
// 새 프로세스를 띄우지 않아 WindowServer 포트가 쌓이지 않게 합니다.
// 창 순서(System Events windows = 앞→뒤)대로 이름·위치·크기·최소화를 한 번에 묶어
// W 줄로 보냅니다. 정렬 스크립트는 이 값을 파일로 받아 창을 옮길 때마다
// osascript를 새로 띄우지 않습니다.
var se = Application('System Events');
var fh = $.NSFileHandle.fileHandleWithStandardOutput;
function out(s){ fh.writeData($(s + "\n").dataUsingEncoding($.NSUTF8StringEncoding)); }
function pause(sec){ $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(sec)); }
function envStr(name){
  try {
    var v = $.NSProcessInfo.processInfo.environment.objectForKey(name);
    if (v && v.js) return String(v.js);
  } catch (e) {}
  return '';
}
var lastDisplay = 0;
function displayCheck(){
  try {
    var wanted = envStr('KAKAO_TILE_DISPLAY').toLowerCase();
    var idxStr = envStr('KAKAO_TILE_DISPLAY_INDEX');
    var ss = $.NSScreen.screens, found = false;
    if (idxStr !== '') {
      var idx = parseInt(idxStr, 10);
      found = (idx >= 0 && idx < ss.count);
    } else if (wanted) {
      for (var i = 0; i < ss.count; i++) {
        var name = (ss.objectAtIndex(i).localizedName.js || '').toLowerCase();
        if (name.indexOf(wanted) !== -1) { found = true; break; }
      }
    } else {
      found = ss.count > 0;
    }
    out('D ' + (found ? 1 : 0));
  } catch (e) { out('D 1'); }
}
function safeArr(f){ try { var v = f(); return v || []; } catch (e) { return null; } }
displayCheck();
lastDisplay = Date.now();
while (true) {
  try {
    var p = se.processes.whose({name: 'KakaoTalk'});
    if (p.length === 0) { out('NO_PROCESS'); }
    else {
      var ws = p[0].windows;
      var names = ws.name();
      var pos = safeArr(function(){ return ws.position(); });
      var siz = safeArr(function(){ return ws.size(); });
      var mins = safeArr(function(){ return ws.attributes.byName('AXMinimized').value(); });
      var arr = [];
      for (var i = 0; i < names.length; i++) {
        var n = names[i];
        if (n === null || n === undefined) n = '';
        var o = {n: String(n)};
        if (pos && siz && pos[i] && siz[i]) {
          o.x = Math.round(pos[i][0]); o.y = Math.round(pos[i][1]);
          o.w = Math.round(siz[i][0]); o.h = Math.round(siz[i][1]);
        }
        o.m = (mins && mins[i] === true) ? true : false;
        arr.push(o);
      }
      out('W ' + JSON.stringify(arr));
    }
  } catch (e) { out('ERR ' + String(e).slice(0, 150)); }
  if (Date.now() - lastDisplay >= 10000) { displayCheck(); lastDisplay = Date.now(); }
  pause(0.25);
}
