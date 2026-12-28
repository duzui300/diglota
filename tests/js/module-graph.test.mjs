import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');
const UI_JS_ROOT = path.join(ROOT, 'packages/ui/static/js');
const EXT_JS_ROOT = path.join(ROOT, 'packages/extension');

const STATIC_SPECIFIER_RE = /(?:^|[\n;])\s*(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]/gm;
const DYNAMIC_IMPORT_RE = /\bimport\s*\(\s*['"]([^'"]+)['"]\s*\)/g;

const LAYER_RANK = {
  lib: 0,
  components: 1,
  modals: 2,
  views: 2,
  main: 3,
};

function stripComments(source) {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:\\])\/\/.*$/gm, '$1');
}

function collectJsFiles(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      out.push(...collectJsFiles(full));
    } else if (entry.isFile() && entry.name.endsWith('.js')) {
      out.push(full);
    }
  }
  return out.sort();
}

export function extractRelativeImports(source) {
  const cleaned = stripComments(source);
  const specifiers = new Set();
  for (const re of [STATIC_SPECIFIER_RE, DYNAMIC_IMPORT_RE]) {
    re.lastIndex = 0;
    let match;
    while ((match = re.exec(cleaned)) !== null) {
      const spec = match[1];
      if (spec && spec.startsWith('.')) specifiers.add(spec);
    }
  }
  return [...specifiers];
}

export function layerOf(relPath) {
  const normalized = relPath.replace(/\\/g, '/');
  if (normalized === 'main.js') return 'main';
  const top = normalized.split('/')[0];
  return Object.prototype.hasOwnProperty.call(LAYER_RANK, top) ? top : 'other';
}

export function findCycles(graph) {
  const visited = new Set();
  const inStack = new Set();
  const stack = [];
  const cycles = [];

  function dfs(node) {
    visited.add(node);
    inStack.add(node);
    stack.push(node);
    for (const next of (graph.get(node) || [])) {
      if (!visited.has(next)) {
        dfs(next);
      } else if (inStack.has(next)) {
        const idx = stack.indexOf(next);
        cycles.push([...stack.slice(idx), next]);
      }
    }
    stack.pop();
    inStack.delete(node);
  }

  for (const node of [...graph.keys()].sort()) {
    if (!visited.has(node)) dfs(node);
  }
  return cycles;
}

export function findUpwardEdges(graph) {
  const violations = [];
  for (const [from, targets] of graph.entries()) {
    const fromLayer = layerOf(from);
    const fromRank = LAYER_RANK[fromLayer];
    if (fromRank === undefined) continue;
    for (const to of targets) {
      const toLayer = layerOf(to);
      const toRank = LAYER_RANK[toLayer];
      if (toRank === undefined) continue;
      if (toRank > fromRank) {
        violations.push({ from, fromLayer, to, toLayer });
      }
    }
  }
  return violations;
}

function buildModuleGraph(rootDir) {
  const files = collectJsFiles(rootDir);
  const graph = new Map();
  const missing = [];
  const normalizedRoot = path.resolve(rootDir);
  for (const file of files) {
    const rel = path.relative(normalizedRoot, file).replace(/\\/g, '/');
    const source = fs.readFileSync(file, 'utf8');
    const deps = [];
    for (const spec of extractRelativeImports(source)) {
      const resolved = path.resolve(path.dirname(file), spec);
      const targetRel = path.relative(normalizedRoot, resolved).replace(/\\/g, '/');
      if (targetRel.startsWith('..') || !fs.existsSync(resolved) || !fs.statSync(resolved).isFile()) {
        missing.push({ from: rel, spec, resolved: targetRel });
      }
      deps.push(targetRel);
    }
    graph.set(rel, deps);
  }
  return { graph, missing };
}

function buildUiModuleGraph() {
  return buildModuleGraph(UI_JS_ROOT).graph;
}

describe('packages/ui/static/js static ES module graph', () => {
  it('has zero missing relative ES module imports', () => {
    const { missing } = buildModuleGraph(UI_JS_ROOT);
    assert.deepEqual(
      missing,
      [],
      `Broken relative ES module imports in UI: ${missing.map((m) => `${m.from} -> ${m.spec}`).join('; ')}`,
    );
  });

  it('has zero circular ES module imports', () => {
    const graph = buildUiModuleGraph();
    const cycles = findCycles(graph);
    assert.deepEqual(
      cycles,
      [],
      `Circular ES module imports detected: ${cycles.map((c) => c.join(' -> ')).join('; ')}`,
    );
  });

  it('has zero upward layer edges across lib -> components -> modals/views -> main', () => {
    const graph = buildUiModuleGraph();
    const violations = findUpwardEdges(graph);
    assert.deepEqual(
      violations,
      [],
      `Upward layer imports detected: ${violations.map((v) => `${v.from} (${v.fromLayer}) -> ${v.to} (${v.toLayer})`).join('; ')}`,
    );
  });

  it('keeps lib/api.js as pure HTTP transport with zero relative imports', () => {
    const apiSrc = fs.readFileSync(path.join(UI_JS_ROOT, 'lib/api.js'), 'utf8');
    assert.deepEqual(extractRelativeImports(apiSrc), []);
  });

  it('keeps lib/language.js as a pure compatibility facade with zero components imports', () => {
    const facadeSrc = fs.readFileSync(path.join(UI_JS_ROOT, 'lib/language.js'), 'utf8');
    const imports = extractRelativeImports(facadeSrc).sort();
    assert.deepEqual(imports, [
      './language-state.js',
      './language-stemmer.js',
      './language-tokenize.js',
      './speech-voices.js',
      './study-text.js',
    ]);
  });

  it('decouples selection-bar.js onto popover-shell.js with acyclic popover component boundaries', () => {
    const graph = buildUiModuleGraph();
    const selectionBarDeps = graph.get('components/selection-bar.js') || [];
    assert.ok(selectionBarDeps.includes('components/popover-shell.js'));
    assert.ok(!selectionBarDeps.includes('components/lookup-popover.js'));
    assert.ok(!selectionBarDeps.includes('components/lookup-entry-view.js'));
    assert.ok(!selectionBarDeps.includes('components/popover-save.js'));

    const shellDeps = graph.get('components/popover-shell.js') || [];
    assert.deepEqual(
      shellDeps.filter((dep) => dep.startsWith('components/')),
      [],
      'popover-shell.js must remain a leaf component module',
    );

    const saveDeps = graph.get('components/popover-save.js') || [];
    assert.ok(!saveDeps.includes('components/lookup-popover.js'));

    const entryViewDeps = graph.get('components/lookup-entry-view.js') || [];
    assert.ok(!entryViewDeps.includes('components/lookup-popover.js'));
  });

  it('detects injected cycles and upward edges in synthetic graphs', () => {
    const cyclic = new Map([
      ['lib/a.js', ['lib/b.js']],
      ['lib/b.js', ['lib/a.js']],
    ]);
    assert.equal(findCycles(cyclic).length > 0, true);

    const upward = new Map([
      ['lib/a.js', ['components/shell.js']],
      ['components/palette.js', ['modals/modals.js']],
    ]);
    const violations = findUpwardEdges(upward);
    assert.equal(violations.length, 2);
  });
});

describe('packages/extension static ES module graph', () => {
  it('has zero broken relative ES module imports', () => {
    const { graph, missing } = buildModuleGraph(EXT_JS_ROOT);
    assert.ok(graph.size > 0, 'expected JS files in packages/extension');
    assert.deepEqual(
      missing,
      [],
      `Broken relative ES module imports in extension: ${missing.map((m) => `${m.from} -> ${m.spec}`).join('; ')}`,
    );
  });

  it('has zero circular ES module imports', () => {
    const { graph } = buildModuleGraph(EXT_JS_ROOT);
    const cycles = findCycles(graph);
    assert.deepEqual(
      cycles,
      [],
      `Circular ES module imports in extension: ${cycles.map((c) => c.join(' -> ')).join('; ')}`,
    );
  });
});
