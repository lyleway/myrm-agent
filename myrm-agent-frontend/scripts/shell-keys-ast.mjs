/**
 * AST and template-literal helpers for the chat shell locale key extractor.
 * Kept separate from shell-keys.mjs so both modules stay within the line budget.
 */

export function walkAst(node, visit) {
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

export function literalString(node) {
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

function quasiText(quasi) {
  return quasi?.value.cooked ?? quasi?.value.raw ?? '';
}

export function templatePrefix(node) {
  if (node?.type !== 'TemplateLiteral' || node.expressions.length === 0) {
    return null;
  }
  return quasiText(node.quasis[0]);
}

export function templateSuffix(node) {
  if (node?.type !== 'TemplateLiteral' || node.expressions.length === 0) {
    return null;
  }
  if (quasiText(node.quasis[0]) !== '') {
    return null;
  }
  const last = quasiText(node.quasis[node.quasis.length - 1]);
  const match = /^\.([A-Za-z0-9_]+)$/.exec(last);
  return match ? match[1] : null;
}

export function resolveTemplateLiteral(node, stringConstants) {
  if (node?.type !== 'TemplateLiteral' || node.expressions.length === 0) {
    return null;
  }
  let resolved = '';
  for (let index = 0; index < node.quasis.length; index += 1) {
    resolved += quasiText(node.quasis[index]);
    const expression = node.expressions[index];
    if (!expression) {
      continue;
    }
    if (expression.type !== 'Identifier' || !stringConstants.has(expression.name)) {
      return null;
    }
    resolved += stringConstants.get(expression.name);
  }
  return resolved;
}

export function templatePattern(node, stringConstants) {
  if (node?.type !== 'TemplateLiteral' || node.expressions.length === 0) {
    return null;
  }
  let prefix = '';
  for (let index = 0; index < node.quasis.length; index += 1) {
    prefix += quasiText(node.quasis[index]);
    const expression = node.expressions[index];
    if (!expression) {
      continue;
    }
    if (expression.type === 'Identifier' && stringConstants.has(expression.name)) {
      prefix += stringConstants.get(expression.name);
    } else {
      break;
    }
  }
  const suffix = quasiText(node.quasis[node.quasis.length - 1]);
  if (!prefix.includes('.') || !/^\.[A-Za-z0-9_]+$/.test(suffix)) {
    return null;
  }
  return { prefix, suffix };
}
