/**
 * The product copy must not promise that the cron tool shows up on demand.
 *
 * With the Cron switch off the agent has no cron tool: the only mount path is the switch, and capability discovery
 * searches the skills bound to the agent, never the built-in tools. A sentence that ties scheduled tasks to discovery
 * or on-demand loading sends the person to a chat request that cannot work and raises no error, so no static gate
 * sees it.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

import { locales } from '@/i18n/config';

type Messages = { [key: string]: string | string[] | Messages };

const CRON_SUBJECT = /cron|scheduled task|定时任务/i;
const DISCOVERY_PROMISE = /discover|on[- ]demand|lazy|lazily|能力发现|按需|懒加载|延迟加载/i;

function leaves(node: Messages | string[] | string, path: string): Array<[string, string]> {
  if (typeof node === 'string') {
    return [[path, node]];
  }
  const entries: Array<[string, string | string[] | Messages]> = Array.isArray(node)
    ? node.map((item, index): [string, string] => [String(index), item])
    : Object.entries(node);
  return entries.flatMap(([key, child]) => leaves(child, path ? `${path}.${key}` : key));
}

describe('cron copy', () => {
  it.each(locales)('%s: no string ties scheduled tasks to discovery or on-demand loading', (locale) => {
    const messages = JSON.parse(readFileSync(join(process.cwd(), 'locales', `${locale}.json`), 'utf-8')) as Messages;

    const offenders = leaves(messages, '')
      .filter(([, text]) => CRON_SUBJECT.test(text) && DISCOVERY_PROMISE.test(text))
      .map(([key]) => key);

    expect(offenders).toEqual([]);
  });
});
