/**
 * [INPUT]
 * - 审批卡的原入参（模型要调用的参数）、它的输入条目（工具入参的 [key, value] 列表）与用户在编辑视图里改过的文本
 *
 * [OUTPUT]
 * - initialEditedArgs: 把入参条目转成编辑视图的初始文本
 * - isMultilineValue: 判断一个入参的初始文本是否跨行，编辑视图据此在单行与多行输入框之间选
 * - buildEditedArgs: 把编辑后的文本合回整份原入参：文本没改的键取原值，改过的键按原值的类型还原，写不成该类型的字段一并指出
 * - hasEditedChanges: 判断编辑后的文本相对原入参是否有改动
 *
 * [POS]
 * 审批卡「编辑后批准」的纯函数部分：文本与入参之间的互转与比较，不依赖 React。
 * 回传规则与服务端的还原规则共用一份用例：`shared/config/approval_edit_vectors.json`。
 */

export type InputEntry = [string, unknown];

function stringifyEntryValue(value: unknown): string {
  if (typeof value === 'string') {
    return value;
  }
  if (value === undefined || value === null) {
    return '';
  }
  return JSON.stringify(value, null, 2);
}

export function initialEditedArgs(entries: InputEntry[]): Record<string, string> {
  const initial: Record<string, string> = {};
  for (const [key, value] of entries) {
    initial[key] = stringifyEntryValue(value);
  }
  return initial;
}

/** 入参的初始文本是否跨行（脚本、补丁、排版过的 JSON）：单行输入框会去掉换行，这样的值要放进多行框。 */
export function isMultilineValue(value: unknown): boolean {
  return /[\r\n]/.test(stringifyEntryValue(value));
}

function jsonKind(value: unknown): string {
  if (value === null) {
    return 'null';
  }
  return Array.isArray(value) ? 'array' : typeof value;
}

/**
 * 改过的文本在原值位置上代表的值；写不成该类型时返回 undefined。
 * 字符串无论读起来像什么都仍是字符串（`"42"`、`"true"`、`"{\"a\": 1}"` 改完还是文本）；数字、布尔、对象、数组
 * 必须写回同类型的 JSON，否则「数字」会悄悄变成一句话；原值是 null 或缺省的没有类型可循，
 * 能解析成 JSON 就取该 JSON，否则当字符串。
 */
function retype(original: unknown, text: string): { value: unknown } | undefined {
  if (typeof original === 'string') {
    return { value: text };
  }
  const untyped = original === null || original === undefined;
  try {
    const value: unknown = JSON.parse(text);
    return untyped || jsonKind(value) === jsonKind(original) ? { value } : undefined;
  } catch {
    return untyped ? { value: text } : undefined;
  }
}

/**
 * 编辑后整份回传的入参：原入参的每个键都在（编辑视图没列出的键也保留）；文本仍是编辑起点的键取原值，
 * 类型与内容分毫不变（`"0123"`、`"true"`、`null`、19 位的 ID、对象里被遮蔽的令牌）；只有文本改过的键才按原值类型还原。
 * `invalidFields` 是写成了该键放不下的类型的字段，有它时调用方不得提交编辑。
 */
export function buildEditedArgs(
  original: Record<string, unknown>,
  editedArgs: Record<string, string>,
): { args: Record<string, unknown>; invalidFields: string[] } {
  const entries: InputEntry[] = [];
  const invalidFields: string[] = [];

  for (const [key, value] of Object.entries(original)) {
    const text = editedArgs[key];
    const untouched = typeof text !== 'string' || text === stringifyEntryValue(value);
    const typed = untouched ? { value } : retype(value, text);
    if (typed) {
      entries.push([key, typed.value]);
    } else {
      invalidFields.push(key);
    }
  }
  // fromEntries 以定义的方式建键，名为 __proto__ 的入参不会被当成原型赋值而丢掉。
  return { args: Object.fromEntries(entries), invalidFields };
}

/** 与编辑视图的初始文本同一口径比较：入参里的 null / 缺省值没被改过就不算改动。 */
export function hasEditedChanges(entries: InputEntry[], editedArgs: Record<string, string>): boolean {
  return entries.some(([key, original]) => editedArgs[key] !== stringifyEntryValue(original));
}
