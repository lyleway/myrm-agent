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
import {
  literalString,
  resolveTemplateLiteral,
  templatePattern,
  templatePrefix,
  templateSuffix,
  walkAst,
} from './shell-keys-ast.mjs';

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
  const addSuffixMatch = (literal, namespace) => {
    if (!literal) {
      return;
    }
    const namespacePrefix = namespace ? `${namespace}.` : null;
    if (leafPaths.has(literal) && (!namespacePrefix || literal.startsWith(namespacePrefix))) {
      used.add(literal);
    }
    const suffix = `.${literal}`;
    for (const leaf of leafPaths) {
      if (leaf.endsWith(suffix) && (!namespacePrefix || leaf.startsWith(namespacePrefix))) {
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
    const templatePatterns = [];
    const stringConstants = new Map();
    let needsSuffixFallback = false;

    walkAst(program, (node) => {
      if (node.type === 'VariableDeclarator' && node.id?.type === 'Identifier') {
        const value = literalString(node.init);
        if (value !== null) {
          stringConstants.set(node.id.name, value);
        }
      }
    });

    const isKeyArg = (arg) =>
      arg?.type === 'TemplateLiteral' ||
      ((arg?.type === 'Literal' || arg?.type === 'StringLiteral') && typeof arg.value === 'string');

    const addTranslatedArg = (namespace, arg) => {
      const key = literalString(arg) ?? resolveTemplateLiteral(arg, stringConstants);
      if (key !== null) {
        if (namespace) {
          addPathOrDescendants(`${namespace}.${key}`);
        } else {
          addSuffixMatch(key);
        }
        return;
      }
      const prefix = templatePrefix(arg);
      if (prefix) {
        if (namespace) {
          addPathOrDescendants(`${namespace}.${prefix}`);
        } else {
          addRelativePrefix(prefix);
        }
        return;
      }
      const suffix = templateSuffix(arg);
      if (suffix !== null) {
        addSuffixMatch(suffix, namespace || undefined);
      } else if (namespace) {
        addPrefix(`${namespace}.`);
      } else {
        needsSuffixFallback = true;
      }
    };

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
        const literal = literalString(node) ?? resolveTemplateLiteral(node, stringConstants);
        if (literal !== null) {
          stringLiterals.add(literal);
        } else {
          const prefix = templatePrefix(node);
          if (prefix) {
            templatePrefixes.add(prefix);
          }
          const pattern = templatePattern(node, stringConstants);
          if (pattern) {
            templatePatterns.push(pattern);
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
        (arg) => arg?.type === 'Identifier' && (bindings.has(arg.name) || looksLikeTranslatorIdentifier(arg.name)),
      );
      if (!boundName && passedTranslators.length > 0 && node.callee?.type === 'Identifier') {
        for (const translatorArg of passedTranslators) {
          const namespaces = bindings.get(translatorArg.name);
          const namespaceList = namespaces ? [...namespaces] : [null];
          for (const namespace of namespaceList) {
            if (namespace === '*') {
              for (const leaf of leafPaths) {
                used.add(leaf);
              }
              continue;
            }
            for (const arg of node.arguments ?? []) {
              if (arg !== translatorArg && isKeyArg(arg)) {
                addTranslatedArg(namespace, arg);
              }
            }
          }
        }
        return;
      }
      if (boundName) {
        const arg = node.arguments?.[0];
        for (const namespace of bindings.get(boundName)) {
          if (namespace === '*') {
            used.clear();
            for (const leaf of leafPaths) {
              used.add(leaf);
            }
            continue;
          }
          addTranslatedArg(namespace, arg);
        }
        return;
      }
      if (node.callee?.type === 'MemberExpression') {
        const prop = node.callee.property?.type === 'Identifier' ? node.callee.property.name : null;
        const object = node.callee.object;
        const isMemberTranslator =
          prop !== null &&
          (looksLikeTranslatorIdentifier(prop) ||
            (TRANSLATOR_METHODS.has(prop) &&
              object?.type === 'Identifier' &&
              looksLikeTranslatorIdentifier(object.name)));
        if (isMemberTranslator) {
          addTranslatedArg(null, node.arguments?.[0]);
          return;
        }
      }
      if (node.callee?.type === 'Identifier' && looksLikeTranslatorIdentifier(node.callee.name)) {
        if (!bindings.has(node.callee.name)) {
          addTranslatedArg(null, node.arguments?.[0]);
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
    for (const { prefix, suffix } of templatePatterns) {
      for (const leaf of leafPaths) {
        if (leaf.startsWith(prefix) && leaf.endsWith(suffix) && leaf.length > prefix.length + suffix.length) {
          used.add(leaf);
        }
      }
    }
  }

  return used;
}
