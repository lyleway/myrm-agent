/**
 * [INPUT]
 * - None (pure)
 *
 * [OUTPUT]
 * - HelperKey, HELPER_KEYS: The keys a touch keyboard lacks, in the order they are offered
 * - helperKeySequence: What a terminal program receives when one of them is pressed
 *
 * [POS]
 * Key table of the on-screen helper row. A program that switches the cursor keys to application mode (an editor, a pager)
 * expects a different sequence for the arrows, so the sequence depends on the emulator's current mode.
 */

export type HelperKey = 'escape' | 'tab' | 'interrupt' | 'endOfInput' | 'up' | 'down' | 'left' | 'right';

export const HELPER_KEYS: readonly HelperKey[] = [
  'escape',
  'tab',
  'interrupt',
  'endOfInput',
  'up',
  'down',
  'left',
  'right',
];

const ARROW_FINAL: Record<'up' | 'down' | 'right' | 'left', string> = { up: 'A', down: 'B', right: 'C', left: 'D' };

export function helperKeySequence(key: HelperKey, applicationCursorKeys: boolean): string {
  switch (key) {
    case 'escape':
      return '\x1b';
    case 'tab':
      return '\t';
    case 'interrupt':
      return '\x03';
    case 'endOfInput':
      return '\x04';
    default:
      return `\x1b${applicationCursorKeys ? 'O' : '['}${ARROW_FINAL[key]}`;
  }
}
