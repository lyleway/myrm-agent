/**
 * [INPUT]
 * - (none)
 *
 * [OUTPUT]
 * - BilingualText: 一行审批文案的英文与中文两版
 * - parseBilingualText: 把线上收到的值收窄为两版都是字符串的文案，缺任一版即无文案
 * - pickBilingualText: 按界面语言取其中一版
 *
 * [POS]
 * 壳命令的白话解释与工具调用的摘要都以这个形状到达；卡片各自按界面语言取一行。
 */

export interface BilingualText {
  en: string;
  zh: string;
}

export function parseBilingualText(value: unknown): BilingualText | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return undefined;
  }
  const { en, zh } = value as Record<string, unknown>;
  return typeof en === 'string' && typeof zh === 'string' ? { en, zh } : undefined;
}

/** Chinese for every Chinese interface locale, English for the rest, so a card never shows both at once. */
export function pickBilingualText(text: BilingualText, locale: string): string {
  return locale.startsWith('zh') ? text.zh : text.en;
}
