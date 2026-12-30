/**
 * Derives the chat-route locale key subset from the real source import graph.
 *
 * The chat shell bundle only carries keys reachable from the entry and the two chat routes (including their lazy
 * panels); non-chat settings/vertical pages live in the deferred bundle. Translator bindings are read from the AST
 * (oxc-parser), dynamic keys fall back to whole namespaces (or template prefixes), and any string literal that is a
 * full locale key is kept so helper/toast key constants are not missed.
 */
import { existsSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { parseSync } from 'oxc-parser';

const IMPORT_RE = /(?:from\s+|import\s*\(\s*|import\s+)['"]([^'"]+)['"]/g;
const TRANSLATION_HOOKS = new Set(['useTranslations', 'getTranslations']);
const TRANSLATOR_METHODS = new Set(['rich', 'markup', 'raw', 'has', 'format', 'formatMessage']);

function resolveSource(root, specifier, fromFile) {
  let base;
  if (specifier.startsWith('@/')) {
    base = path.join(root, 'src', specifier.slice(2));
  } else if (specifier.startsWith('.')) {
    base = path.resolve(path.dirname(fromFile), specifier);
  } else {
    return null;
  }
  for (const suffix of ['', '.ts', '.tsx', '/index.ts', '/index.tsx']) {
    const candidate = base + suffix;
    if (existsSync(candidate) && statSync(candidate).isFile()) {
      return candidate;
    }
  }
  return null;
}

export function collectChatReachableFiles(frontendRoot) {
  const roots = ['src/main.tsx', 'src/app/page.tsx', 'src/app/[chatId]/page.tsx', 'src/app/router.tsx'].map(
    (relative) => path.join(frontendRoot, relative),
  );
  const files = new Set();
  const queue = [...roots];
  while (queue.length > 0) {
    const file = queue.pop();
    if (!file || files.has(file)) {
      continue;
    }
    if (!existsSync(file) || !statSync(file).isFile() || !/\.(ts|tsx)$/.test(file)) {
      continue;
    }
    if (file.includes('__tests__') || /\.test\./.test(file)) {
      continue;
    }
    files.add(file);
    const source = readFileSync(file, 'utf-8');
    const relative = path.relative(frontendRoot, file).replaceAll('\\', '/');
    for (const match of source.matchAll(IMPORT_RE)) {
      const specifier = match[1];
      if (
        relative === 'src/app/router.tsx' &&
        specifier.startsWith('./') &&
        specifier.includes('page') &&
        specifier !== './page' &&
        specifier !== './[chatId]/page'
      ) {
        continue;
      }
      const next = resolveSource(frontendRoot, specifier, file);
      if (next) {
        queue.push(next);
      }
    }
  }
  return files;
}

export function collectLocaleLeafPaths(messages) {
  const paths = new Set();
  const walk = (node, prefix) => {
    if (node !== null && typeof node === 'object' && !Array.isArray(node)) {
      const entries = Object.entries(node);
      if (entries.length === 0 && prefix) {
        paths.add(prefix);
      }
      for (const [key, value] of entries) {
        walk(value, prefix ? `${prefix}.${key}` : key);
      }
    } else if (prefix) {
      paths.add(prefix);
    }
  };
  walk(messages, '');
  return paths;
}

function walkAst(node, visit) {
  if (!node || typeof node !== 'object') {
    return;
  }
  if (Array.isArray(node)) {
    for (const item of node) {
      walkAst(item, visit);
    }
    return;
  }
  if (typeof node.type === 'string') {
    visit(node);
  }
  for (const [key, value] of Object.entries(node)) {
    if (key === 'parent') {
      continue;
    }
    if (value && typeof value === 'object') {
      walkAst(value, visit);
    }
  }
}

function literalString(node) {
  if (!node) {
    return null;
  }
  if ((node.type === 'Literal' || node.type === 'StringLiteral') && typeof node.value === 'string') {
    return node.value;
  }
  if (node.type === 'TemplateLiteral' && node.expressions.length === 0) {
    return node.quasis.map((quasi) => quasi.value.cooked ?? quasi.value.raw).join('');
  }
  return null;
}

function templatePrefix(node) {
  if (node?.type !== 'TemplateLiteral' || node.expressions.length === 0) {
    return null;
  }
  return node.quasis[0]?.value.cooked ?? node.quasis[0]?.value.raw ?? '';
}

function translatorCallee(node, bindings) {
  if (node.callee?.type === 'Identifier' && bindings.has(node.callee.name)) {
    return node.callee.name;
  }
  if (
    node.callee?.type === 'MemberExpression' &&
    node.callee.object?.type === 'Identifier' &&
    bindings.has(node.callee.object.name) &&
    node.callee.property?.type === 'Identifier' &&
    TRANSLATOR_METHODS.has(node.callee.property.name)
  ) {
    return node.callee.object.name;
  }
  return null;
}

function looksLikeTranslatorIdentifier(name) {
  return /^t(?:$|[A-Z])/.test(name);
}

/**
 * Returns the full locale leaf paths that must stay in the chat shell bundle.
 * `leafPaths` is the set from `collectLocaleLeafPaths`.
 */
export function collectChatUsedLocaleKeys(frontendRoot, leafPaths) {
  const used = new Set();
  const addPathOrDescendants = (fullPath) => {
    if (!fullPath) {
      return;
    }
    if (leafPaths.has(fullPath)) {
      used.add(fullPath);
      return;
    }
    const prefix = fullPath.endsWith('.') ? fullPath : `${fullPath}.`;
    for (const leaf of leafPaths) {
      if (leaf.startsWith(prefix)) {
        used.add(leaf);
      }
    }
  };
  const addPrefix = (prefix) => {
    if (!prefix) {
      return;
    }
    for (const leaf of leafPaths) {
      if (leaf.startsWith(prefix)) {
        used.add(leaf);
      }
    }
  };
  const addSuffixMatch = (literal) => {
    if (!literal) {
      return;
    }
    if (leafPaths.has(literal)) {
      used.add(literal);
    }
    const suffix = `.${literal}`;
    for (const leaf of leafPaths) {
      if (leaf.endsWith(suffix)) {
        used.add(leaf);
      }
    }
  };
  const addRelativePrefix = (prefix) => {
    if (!prefix) {
      return;
    }
    addPrefix(prefix);
    const suffix = `.${prefix}`;
    for (const leaf of leafPaths) {
      if (leaf.includes(suffix)) {
        used.add(leaf);
      }
    }
  };

  const files = collectChatReachableFiles(frontendRoot);
  for (const file of files) {
    const source = readFileSync(file, 'utf-8');
    const { program, errors } = parseSync(file, source, {
      lang: file.endsWith('x') ? 'tsx' : 'ts',
    });
    if (errors.some((error) => error.severity === 'Error')) {
      throw new Error(`Cannot parse chat-reachable source: ${path.relative(frontendRoot, file)}`);
    }

    const hookNames = new Set(TRANSLATION_HOOKS);
    const bindings = new Map();
    const stringLiterals = new Set();
    const templatePrefixes = new Set();
    let needsSuffixFallback = false;

    walkAst(program, (node) => {
      if (node.type === 'ImportDeclaration' && node.source?.value === 'use-intl') {
        for (const specifier of node.specifiers ?? []) {
          if (
            specifier.type === 'ImportSpecifier' &&
            specifier.imported?.type === 'Identifier' &&
            TRANSLATION_HOOKS.has(specifier.imported.name) &&
            specifier.local?.type === 'Identifier'
          ) {
            hookNames.add(specifier.local.name);
          }
        }
      }
      if ((node.type === 'Literal' || node.type === 'StringLiteral') && typeof node.value === 'string') {
        stringLiterals.add(node.value);
      } else if (node.type === 'TemplateLiteral') {
        const literal = literalString(node);
        if (literal !== null) {
          stringLiterals.add(literal);
        } else {
          const prefix = templatePrefix(node);
          if (prefix) {
            templatePrefixes.add(prefix);
          }
        }
      }
      if (node.type === 'VariableDeclarator' && node.id?.type === 'Identifier' && node.init?.type === 'CallExpression') {
        const callee = node.init.callee;
        const isHook = callee?.type === 'Identifier' && hookNames.has(callee.name);
        if (isHook) {
          const arg = node.init.arguments?.[0];
          const argString = literalString(arg);
          const namespace = arg ? (argString ?? '*') : '';
          if (!bindings.has(node.id.name)) {
            bindings.set(node.id.name, new Set());
          }
          bindings.get(node.id.name).add(namespace);
        }
      }
    });

    walkAst(program, (node) => {
      if (node.type !== 'CallExpression') {
        return;
      }
      const boundName = translatorCallee(node, bindings);
      const passedTranslators = (node.arguments ?? []).filter(
        (arg) => arg?.type === 'Identifier' && bindings.has(arg.name),
      );
      if (!boundName && passedTranslators.length > 0 && node.callee?.type === 'Identifier') {
        for (const translatorArg of passedTranslators) {
          for (const namespace of bindings.get(translatorArg.name)) {
            if (namespace === '*') {
              for (const leaf of leafPaths) {
                used.add(leaf);
              }
              continue;
            }
            for (const arg of node.arguments ?? []) {
              if (arg === translatorArg) {
                continue;
              }
              const key = literalString(arg);
              if (key !== null) {
                addPathOrDescendants(namespace ? `${namespace}.${key}` : key);
                continue;
              }
              const prefix = templatePrefix(arg);
              if (prefix !== null) {
                if (namespace) {
                  addPathOrDescendants(`${namespace}.${prefix}`);
                } else {
                  addRelativePrefix(prefix);
                }
              }
            }
          }
        }
        return;
      }
      if (boundName) {
        const arg = node.arguments?.[0];
        const key = literalString(arg);
        const prefix = templatePrefix(arg);
        for (const namespace of bindings.get(boundName)) {
          if (namespace === '*') {
            used.clear();
            for (const leaf of leafPaths) {
              used.add(leaf);
            }
            continue;
          }
          if (key !== null) {
            addPathOrDescendants(namespace ? `${namespace}.${key}` : key);
          } else if (prefix !== null) {
            addPathOrDescendants(namespace ? `${namespace}.${prefix}` : prefix);
          } else if (namespace) {
            addPrefix(`${namespace}.`);
          } else {
            needsSuffixFallback = true;
          }
        }
        return;
      }
      if (node.callee?.type === 'Identifier' && looksLikeTranslatorIdentifier(node.callee.name)) {
        if (bindings.has(node.callee.name)) {
          return;
        }
        const arg = node.arguments?.[0];
        const key = literalString(arg);
        const prefix = templatePrefix(arg);
        if (key !== null) {
          addSuffixMatch(key);
        } else if (prefix !== null) {
          addRelativePrefix(prefix);
        } else {
          needsSuffixFallback = true;
        }
      }
    });

    for (const literal of stringLiterals) {
      if (leafPaths.has(literal)) {
        used.add(literal);
      }
      if (needsSuffixFallback && literal.length >= 2) {
        addSuffixMatch(literal);
      }
    }
    for (const prefix of templatePrefixes) {
      if (prefix.includes('.')) {
        addPrefix(prefix);
      }
      if (needsSuffixFallback) {
        addRelativePrefix(prefix);
      }
    }
  }

  return used;
}
