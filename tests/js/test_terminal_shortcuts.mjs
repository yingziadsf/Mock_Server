import assert from 'node:assert/strict';
import { resolveCtrlCAction } from '../../frontend/src/utils/terminal-shortcuts.js';

const cases = [
  [{}, 'interrupt'],
  [{ hasSelection: false }, 'interrupt'],
  [{ hasSelection: true }, 'copy'],
  [{ shiftKey: true }, 'copy'],
  [{ shiftKey: true, hasSelection: false }, 'copy'],
  [{ editable: true }, 'native'],
  [{ editable: true, hasSelection: true }, 'native'],
];
for (const [input, expected] of cases) {
  assert.equal(resolveCtrlCAction(input), expected, JSON.stringify(input));
}
console.log(`PASS terminal Ctrl+C action: ${cases.length}/${cases.length}`);
