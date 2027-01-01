#!/usr/bin/env node
/**
 * Split monolithic locales/{lang}.json into locales/namespaces/{lang}/ for lazy loading.
 * SSOT for translators remains locales/{lang}.json — run before dev/build/test.
 */

import { spawnSync } from 'child_process';
import { existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'fs';
import { dirname, resolve } from 'path';
import { fileURLToPath } from 'url';
import { collectChatUsedLocaleKeys, collectLocaleLeafPaths } from './shell-keys.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const rootDir = resolve(__dirname, '..');
const languages = ['zh', 'en'];
const namespacesRoot = resolve(rootDir, 'locales/namespaces');
const manifestPath = resolve(namespacesRoot, 'manifest.json');
const localeManifestPath = resolve(rootDir, 'src/i18n/locale-manifest.ts');

/**
 * Concurrent readers (dev server, vitest, other sessions) must never observe a missing or
 * half-written namespace file, so files are replaced via same-dir rename and only
 * stale entries are pruned afterwards — the locale directory is never wiped.
 */
function writeJson(filePath, value) {
  mkdirSync(dirname(filePath), { recursive: true });
  const next = `${JSON.stringify(value, null, 2)}\n`;
  if (existsSync(filePath) && readFileSync(filePath, 'utf-8') === next) {
    return;
  }
  const tmpPath = `${filePath}.${process.pid}.tmp`;
  writeFileSync(tmpPath, next, 'utf-8');
  renameSync(tmpPath, filePath);
}

/** macOS/Windows: agent.json and Agent.json collide — encode mixed-case namespaces. */
function namespaceFilename(namespace) {
  if (namespace !== namespace.toLowerCase()) {
    return `@${namespace}.json`;
  }
  return `${namespace}.json`;
}

/** Remove files/dirs under `dirPath` that are not in `keep` (in-flight `.tmp` files of peers are left alone). */
function pruneStale(dirPath, keep) {
  for (const entry of readdirSync(dirPath)) {
    if (!keep.has(entry) && !entry.endsWith('.tmp')) {
      rmSync(resolve(dirPath, entry), { recursive: true, force: true });
    }
  }
}

function tryParseJson(filePath) {
  if (!existsSync(filePath)) {
    return null;
  }
  try {
    return JSON.parse(readFileSync(filePath, 'utf-8'));
  } catch {
    return null;
  }
}

function ensureMonolithLocales() {
  const zhPath = resolve(rootDir, 'locales/zh.json');
  if (tryParseJson(zhPath) !== null) {
    return;
  }
  if (!existsSync(manifestPath)) {
    throw new Error(
      'locales/zh.json is invalid and locales/namespaces/manifest.json is missing — '
        + 'restore locale files or run: node scripts/merge-locale-namespaces.mjs',
    );
  }
  const mergeScript = resolve(__dirname, 'merge-locale-namespaces.mjs');
  const result = spawnSync(process.execPath, [mergeScript], {
    cwd: rootDir,
    stdio: 'inherit',
  });
  if (result.status !== 0) {
    process.exit(result.status ?? 1);
  }
}

function loadCanonicalSchema() {
  const zhMessages = tryParseJson(resolve(rootDir, 'locales/zh.json'));
  if (zhMessages !== null) {
    return {
      namespaces: Object.keys(zhMessages).filter((key) => key !== 'settings'),
      settingsSections: Object.keys(zhMessages.settings ?? {}),
      manifestNamespaces: Object.keys(zhMessages),
    };
  }
  const manifest = tryParseJson(manifestPath);
  if (manifest?.namespaces && manifest?.settingsSections) {
    return {
      namespaces: manifest.namespaces.filter((key) => key !== 'settings'),
      settingsSections: manifest.settingsSections,
      manifestNamespaces: manifest.namespaces,
    };
  }
  throw new Error('locales/zh.json is invalid and manifest.json is unavailable');
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function buildSubset(node, prefix, keep) {
  if (!isPlainObject(node)) {
    return keep.has(prefix) ? node : undefined;
  }
  const out = {};
  let has = false;
  for (const [key, value] of Object.entries(node)) {
    const child = buildSubset(value, prefix ? `${prefix}.${key}` : key, keep);
    if (child !== undefined) {
      out[key] = child;
      has = true;
    }
  }
  return has ? out : undefined;
}

function buildComplement(node, prefix, keep) {
  if (!isPlainObject(node)) {
    return keep.has(prefix) ? undefined : node;
  }
  const out = {};
  let has = false;
  for (const [key, value] of Object.entries(node)) {
    const child = buildComplement(value, prefix ? `${prefix}.${key}` : key, keep);
    if (child !== undefined) {
      out[key] = child;
      has = true;
    }
  }
  return has ? out : undefined;
}

function splitShellNamespace(namespace, value, usedPaths) {
  const hasAnyUsed = [...usedPaths].some((path) => path.startsWith(`${namespace}.`));
  if (!hasAnyUsed) {
    return { shell: undefined, deferred: value };
  }
  const shell = buildSubset(value, namespace, usedPaths);
  const deferred = buildComplement(value, namespace, usedPaths);
  return { shell, deferred };
}

function splitShellSettingsSection(section, value, usedPaths) {
  const prefix = `settings.${section}`;
  const shell = buildSubset(value, prefix, usedPaths);
  const deferred = buildComplement(value, prefix, usedPaths);
  return { shell, deferred };
}

function splitLocale(lang, canonicalNamespaces, canonicalSettingsSections, usedPaths) {
  const sourcePath = resolve(rootDir, `locales/${lang}.json`);
  let messages = tryParseJson(sourcePath);
  if (messages === null) {
    ensureMonolithLocales();
    messages = tryParseJson(sourcePath);
  }
  if (messages === null) {
    throw new Error(`Failed to parse locale source: ${sourcePath}`);
  }
  const localeDir = resolve(namespacesRoot, lang);
  mkdirSync(localeDir, { recursive: true });

  const namespaceFiles = canonicalNamespaces.map(namespaceFilename);
  canonicalNamespaces.forEach((namespace, index) => {
    writeJson(resolve(localeDir, namespaceFiles[index]), messages[namespace] ?? {});
  });

  const settingsDir = resolve(localeDir, 'settings');
  mkdirSync(settingsDir, { recursive: true });
  const settings = messages.settings ?? {};
  for (const section of canonicalSettingsSections) {
    const targetFile = resolve(settingsDir, `${section}.json`);
    writeJson(targetFile, settings[section] ?? {});
  }

  const manifestSource = readFileSync(localeManifestPath, 'utf-8');
  const deferredMatch = manifestSource.match(/DEFERRED_NAMESPACES\s*=\s*\[([\s\S]*?)\]\s*as const/);
  const settingsMatch = manifestSource.match(/SSR_SHELL_SETTINGS_SECTIONS\s*=\s*\[([\s\S]*?)\] as const/);
  if (!deferredMatch || !settingsMatch) {
    throw new Error('Could not parse shell bundle configuration from src/i18n/locale-manifest.ts');
  }
  const parseQuoted = (block) => [...block.matchAll(/'([^']+)'/g)].map((match) => match[1]);
  const deferredNamespaces = new Set(parseQuoted(deferredMatch[1]));
  const shellSettingsSections = new Set(parseQuoted(settingsMatch[1]));
  const shellPayload = {};
  const deferredPayload = {};
  for (const namespace of canonicalNamespaces) {
    const value = messages[namespace] ?? {};
    if (deferredNamespaces.has(namespace)) {
      deferredPayload[namespace] = value;
      continue;
    }
    const { shell, deferred } = splitShellNamespace(namespace, value, usedPaths);
    if (shell !== undefined) {
      shellPayload[namespace] = shell;
    }
    if (deferred !== undefined) {
      deferredPayload[namespace] = deferred;
    }
  }
  shellPayload.settings = {};
  deferredPayload.settings = {};
  for (const section of canonicalSettingsSections) {
    const value = settings[section] ?? {};
    if (shellSettingsSections.has(section)) {
      const { shell, deferred } = splitShellSettingsSection(section, value, usedPaths);
      if (shell !== undefined) {
        shellPayload.settings[section] = shell;
      }
      if (deferred !== undefined) {
        deferredPayload.settings[section] = deferred;
      }
    } else {
      deferredPayload.settings[section] = value;
    }
  }
  writeJson(resolve(localeDir, 'shell.json'), shellPayload);
  writeJson(resolve(localeDir, 'deferred.json'), deferredPayload);

  pruneStale(localeDir, new Set([...namespaceFiles, 'shell.json', 'deferred.json', 'settings']));
  pruneStale(settingsDir, new Set(canonicalSettingsSections.map((section) => `${section}.json`)));
}

ensureMonolithLocales();
const { namespaces, settingsSections, manifestNamespaces } = loadCanonicalSchema();
const canonicalZh = tryParseJson(resolve(rootDir, 'locales/zh.json'));
if (canonicalZh === null) {
  throw new Error('locales/zh.json is unreadable; cannot derive the chat shell key set');
}
const shellUsedPaths = collectChatUsedLocaleKeys(rootDir, collectLocaleLeafPaths(canonicalZh));

for (const lang of languages) {
  splitLocale(lang, namespaces, settingsSections, shellUsedPaths);
  console.log(`split locale namespaces: ${lang}`);
}

// Directories of locales the app does not ship would otherwise linger in the build and the content version.
pruneStale(namespacesRoot, new Set([...languages, 'manifest.json']));

writeJson(manifestPath, {
  languages,
  namespaces: manifestNamespaces,
  settingsSections,
});

console.log(`wrote ${manifestPath}`);
