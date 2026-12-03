const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

test('keyboard stays interactive inside each modal and returns to the page', () => {
  class Element {
    constructor(tag) {
      this.tagName = tag.toUpperCase(); this.children = []; this.dataset = {};
      this.attrs = {}; this.style = {}; this.handlers = {}; this.value = '';
      this.classList = {add() {}, remove() {}};
    }
    setAttribute(k, v) { this.attrs[k] = v; }
    getAttribute(k) { return this.attrs[k] || null; }
    addEventListener(k, fn) { this.handlers[k] = fn; }
    appendChild(el) {
      if (el.parentElement) el.parentElement.children = el.parentElement.children.filter(x => x !== el);
      this.children.push(el); el.parentElement = this; return el;
    }
    set innerHTML(v) { this.children = []; }
    querySelector(selector) {
      const klass = selector.slice(1);
      for (const child of this.children) {
        if ((child.className || '').split(' ').includes(klass)) return child;
        const found = child.querySelector(selector); if (found) return found;
      }
      return null;
    }
    closest() { return this.dialog || null; }
    matches() { return !!this.open; }
    hidePopover() { this.open = false; }
    showPopover() {
      // A top-layer popover remains inert if it is outside the active modal.
      let parent = this.parentElement;
      while (parent && parent !== currentDialog) parent = parent.parentElement;
      assert.ok(!currentDialog || parent === currentDialog, 'keyboard must be a descendant of the active modal');
      this.open = true;
    }
    dispatchEvent() {}
    scrollIntoView() {}
  }
  const body = new Element('body'); let currentDialog = null;
  const document = {body, readyState: 'complete', createElement: t => new Element(t),
    addEventListener() {}, querySelector() { return null; },
    querySelectorAll() { return currentDialog ? [currentDialog] : []; }};
  class Input extends Element { constructor(dialog) { super('input'); this.dialog = dialog; } }
  Object.defineProperty(Input.prototype, 'value', {get() { return this.val || ''; }, set(v) { this.val = v; }});
  const sandbox = {document, window: {HTMLInputElement: Input}, CSS: {escape: x => x},
    Event: class {}, setTimeout() {}, console};
  vm.runInNewContext(fs.readFileSync('tebupi_web/static/virtual_keyboard.js', 'utf8'), sandbox);
  const keyboard = body.children[0];
  for (const modal of [new Element('dialog'), new Element('dialog'), null]) {
    currentDialog = modal; const input = new Input(modal);
    sandbox.window.TebuPiKeyboard.showForInput(input);
    assert.equal(keyboard.parentElement, modal || body);
    assert.equal(keyboard.open, true);
    const findQ = el => el.children.flatMap(c => [c, ...findQ(c)]);
    const q = findQ(keyboard).find(el => el.textContent === 'q');
    q.handlers.click({preventDefault() {}, stopPropagation() {}});
    assert.equal(input.value, 'q');
    sandbox.window.TebuPiKeyboard.hide();
  }
});
