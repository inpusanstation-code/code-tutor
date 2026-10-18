// 작업본 이력(ui/exhist.js) 시험 — node tests/exhist_test.js  (tests/test_explain_edit.py가 node로 부른다)
const assert = require('assert');
const { WorkHistory } = require('../ui/exhist.js');
const S = (code, lines) => ({ code, comments: [], chunks: [{ id: 'c1', startLine: lines, endLine: lines }] });

// 저장 후 실행 취소 → 다시 실행 왕복, 저장 상태 표시
let h = new WorkHistory(S('a', 1));
h.push(S('#c\na', 2), '주석 1개 추가');
h.markSaved();
assert.strictEqual(h.dirty, false);
h.undo();
assert.strictEqual(h.current.code, 'a');
assert.strictEqual(h.current.chunks[0].startLine, 1, '실행 취소하면 청크 줄 번호도 같이 돌아감');
assert.strictEqual(h.dirty, true);
assert.strictEqual(h.dirtySteps(), 1);
h.redo();
assert.strictEqual(h.current.code, '#c\na');
assert.strictEqual(h.dirty, false, '다시 실행으로 저장한 단계에 오면 저장됨');

// 실행 취소 후 새 변경 → 다시 실행 비워짐
h.undo();
h.push(S('x', 1), '다른 변경');
assert.strictEqual(h.canRedo, false);
assert.strictEqual(h.steps.length, 2);
assert.strictEqual(h.dirtySteps(), null, '저장한 단계가 이력에서 사라짐 → 저장 안 됨');
assert.strictEqual(h.dirty, true);

// 50단계 초과 → 오래된 것부터 지우고 최초 원본은 바닥에 유지
h = new WorkHistory(S('base', 1));
for (let i = 1; i <= 60; i++) h.push(S('v' + i, 1), '변경 ' + i);
assert.strictEqual(h.steps.length, 51);
assert.strictEqual(h.steps[0].code, 'base');
assert.strictEqual(h.steps[1].code, 'v11');
assert.strictEqual(h.current.code, 'v60');
while (h.canUndo) h.undo();
assert.strictEqual(h.current.code, 'base', '끝까지 실행 취소하면 최초 원본');

// 복원도 한 단계 → 복원 직후 실행 취소하면 복원 직전 상태
h = new WorkHistory(S('orig', 1));
h.push(S('#c\norig', 2), '주석 1개 추가');
h.push(S('orig-from-bak', 1), '최초 원본으로 복원');
assert.strictEqual(h.undoLabel, '최초 원본으로 복원');
h.undo();
assert.strictEqual(h.current.code, '#c\norig');
// 앱을 다시 켠 것처럼: JSON으로 저장했다가 되살려 실행 취소·다시 실행
h = new WorkHistory(S('orig', 1));
h.push(S('#a\norig', 2), '주석 1개 추가'); h.markSaved();
h.push(S('#a\n#b\norig', 3), '주석 1개 추가'); h.undo();
const back = WorkHistory.from(JSON.parse(JSON.stringify(h)));
assert.strictEqual(back.current.code, '#a\norig');
assert.strictEqual(back.dirty, false);
assert.strictEqual(back.redo().code, '#a\n#b\norig');
assert.strictEqual(back.undo().code, '#a\norig');
assert.strictEqual(back.undo().code, 'orig');
assert.strictEqual(back.current.chunks[0].startLine, 1);
assert.strictEqual(WorkHistory.from({ steps: [], pos: 0 }), null, '깨진 이력은 무시');
assert.strictEqual(WorkHistory.from({ steps: [S('a', 1)], pos: 5 }), null);
console.log('exhist ok');
