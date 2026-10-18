/* AI 코드 해설 작업본의 실행 취소·다시 실행 이력 (화면과 node 테스트 양쪽에서 씀 — ladsim.js와 같은 방식)
   한 단계 = 사용자가 확인한 적용 단위 {코드 층, 주석 층, 청크 줄 번호, 라벨}. 바닥(0번)은 최초 원본 상태로 늘 남는다. */
class WorkHistory {
  constructor(base, max = 50) {
    this.max = max;                       // 바닥을 뺀 최대 단계 수
    this.steps = [{...base, label: base.label || '최초 원본'}];
    this.pos = 0;                         // 지금 보고 있는 단계
    this.saved = 0;                       // 마지막으로 저장한 단계 (없어지면 -1)
  }
  get current() { return this.steps[this.pos]; }
  get canUndo() { return this.pos > 0; }
  get canRedo() { return this.pos < this.steps.length - 1; }
  get undoLabel() { return this.canUndo ? this.steps[this.pos].label : ''; }
  get redoLabel() { return this.canRedo ? this.steps[this.pos + 1].label : ''; }
  push(state, label) {                    // 새 변경 → 앞쪽(다시 실행할 것)은 버린다
    this.steps = this.steps.slice(0, this.pos + 1);
    if (this.saved > this.pos) this.saved = -1;
    this.steps.push({...state, label});
    this.pos = this.steps.length - 1;
    while (this.steps.length - 1 > this.max) {      // 넘치면 바닥 바로 위(가장 오래된 변경)부터 지움 — 바닥은 유지
      this.steps.splice(1, 1);
      this.pos--;
      if (this.saved > 1) this.saved--; else if (this.saved === 1) this.saved = -1;
    }
    return this.current;
  }
  undo() { if (this.canUndo) this.pos--; return this.current; }
  redo() { if (this.canRedo) this.pos++; return this.current; }
  markSaved() { this.saved = this.pos; }
  get dirty() { return this.saved !== this.pos; }
  dirtySteps() { return this.saved < 0 ? null : Math.abs(this.pos - this.saved); }   // null: 저장한 단계가 이력에서 빠짐
  toJSON() { return { steps: this.steps, pos: this.pos, saved: this.saved, max: this.max }; }
  static from(o) {                        // 저장해 둔 이력 되살리기 (모양이 틀리면 null)
    if (!o || !Array.isArray(o.steps) || !o.steps.length || !Number.isInteger(o.pos) || o.pos < 0 || o.pos >= o.steps.length) return null;
    const h = new WorkHistory(o.steps[0], o.max || 50);
    h.steps = o.steps.map(s => ({ ...s }));
    h.pos = o.pos;
    h.saved = Number.isInteger(o.saved) && o.saved < o.steps.length ? o.saved : -1;
    return h;
  }
}
if (typeof module !== 'undefined') module.exports = { WorkHistory };
