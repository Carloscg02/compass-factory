import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { inspectPngFile } from '../../scripts/visual-capture.mjs';

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const visualDir = path.join(webRoot, 'test-results', 'visual');
const playwrightBin = path.join(webRoot, 'node_modules', '.bin', 'playwright');

function runLocalCapture(args, envOverrides = {}) {
  const env = { ...process.env, ...envOverrides };
  if (envOverrides.COMPASS_ARTIFACTS_DIR === undefined) delete env.COMPASS_ARTIFACTS_DIR;
  if (envOverrides.COMPASS_EVIDENCE_LABELS === undefined) delete env.COMPASS_EVIDENCE_LABELS;
  return spawnSync('npm', ['run', 'visual:capture', '--', ...args], {
    cwd: webRoot,
    env,
    encoding: 'utf8',
    timeout: 180_000,
  });
}

function factoryEnv(staging, labels) {
  const env = { ...process.env };
  delete env.KBAND_VISUAL_LABELS;
  env.COMPASS_ARTIFACTS_DIR = staging;
  env.COMPASS_EVIDENCE_LABELS = labels;
  return env;
}

function runPlaywright(args, env) {
  return spawnSync(playwrightBin, args, {
    cwd: webRoot,
    env,
    encoding: 'utf8',
    timeout: 180_000,
  });
}

function assertOk(result, label) {
  assert.equal(
    result.status,
    0,
    `${label} failed (status ${result.status})\nSTDOUT:\n${result.stdout}\nSTDERR:\n${result.stderr}`,
  );
}

function listVisual() {
  return fs.readdirSync(visualDir).sort();
}

function assertPng(file, width, height) {
  const info = inspectPngFile(file);
  assert.equal(info.ok, true, `${file}: ${info.message}`);
  assert.equal(info.width, width);
  assert.equal(info.height, height);
  assert.ok(info.size > 0);
}

function buildDigest(distDir) {
  const hash = createHash('sha256');
  for (const name of fs.readdirSync(distDir, { recursive: true, encoding: 'utf8' }).sort()) {
    const file = path.join(distDir, name);
    const stat = fs.lstatSync(file);
    if (stat.isDirectory()) continue;
    hash.update(name).update('\0').update(createHash('sha256').update(fs.readFileSync(file)).digest());
  }
  return hash.digest('hex');
}

function makeStaging() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'visual-capture-staging-'));
}

function cleanupStaging(dir) {
  fs.rmSync(dir, { recursive: true, force: true });
}

test('visual:capture cleans old PNGs, isolates Factory env and writes both viewports', () => {
  fs.mkdirSync(visualDir, { recursive: true });
  fs.writeFileSync(path.join(visualDir, 'old-mobile.png'), 'previous run');
  const staging = makeStaging();
  const sentinel = path.join(staging, 'keep.txt');
  fs.writeFileSync(sentinel, 'untouched');
  try {
    const result = runLocalCapture(
      [
        'order-contract.spec.ts',
        '--labels=order-contract-ready-light',
        '--project=mobile',
        '--project=desktop',
      ],
      {
        COMPASS_ARTIFACTS_DIR: staging,
        COMPASS_EVIDENCE_LABELS: 'order-contract-ready-light',
      },
    );
    assertOk(result, 'visual:capture both projects');
    assert.deepEqual(listVisual(), [
      'order-contract-ready-light-desktop.png',
      'order-contract-ready-light-mobile.png',
    ]);
    assertPng(path.join(visualDir, 'order-contract-ready-light-mobile.png'), 375, 812);
    assertPng(path.join(visualDir, 'order-contract-ready-light-desktop.png'), 1280, 800);
    for (const entry of listVisual()) {
      assert.equal(fs.lstatSync(path.join(visualDir, entry)).isFile(), true);
      assert.ok(!entry.endsWith('.sha256'));
      assert.ok(!entry.includes('criterion-tests'));
      assert.ok(!entry.includes('subdir'));
    }
    assert.deepEqual(fs.readdirSync(staging), ['keep.txt']);
    assert.equal(fs.readFileSync(sentinel, 'utf8'), 'untouched');
    assert.match(result.stdout, /Captura: .*order-contract-ready-light-mobile\.png \(375x812/);
    assert.match(result.stdout, /Captura: .*order-contract-ready-light-desktop\.png \(1280x800/);
  } finally {
    cleanupStaging(staging);
  }
});

test('visual:capture supports desktop only with two labels and replaces previous captures', () => {
  const result = runLocalCapture([
    'order-contract.spec.ts',
    '--labels=order-contract-ready-dark,order-contract-gaps',
    '--project=desktop',
  ]);
  assertOk(result, 'visual:capture desktop two labels');
  assert.deepEqual(listVisual(), [
    'order-contract-gaps-desktop.png',
    'order-contract-ready-dark-desktop.png',
  ]);
  assertPng(path.join(visualDir, 'order-contract-gaps-desktop.png'), 1280, 800);
  assertPng(path.join(visualDir, 'order-contract-ready-dark-desktop.png'), 1280, 800);
});

test('visual:capture supports mobile only and removes previous desktop captures', () => {
  const result = runLocalCapture([
    'order-contract.spec.ts',
    '--labels=order-contract-ready-dark',
    '--project=mobile',
  ]);
  assertOk(result, 'visual:capture mobile only');
  assert.deepEqual(listVisual(), ['order-contract-ready-dark-mobile.png']);
  assertPng(path.join(visualDir, 'order-contract-ready-dark-mobile.png'), 375, 812);
});

test('visual:capture fails when Playwright passes but the requested label produced no PNG', () => {
  const result = runLocalCapture([
    'order-contract.spec.ts',
    '--labels=absent-label',
    '--project=mobile',
  ], {
    COMPASS_ARTIFACTS_DIR: '/tmp/unused-factory-staging',
    COMPASS_EVIDENCE_LABELS: 'absent-label',
  });
  assert.notEqual(result.status, 0);
  const leftovers = fs.existsSync(visualDir) ? listVisual() : [];
  assert.deepEqual(leftovers, []);
  assert.match(result.stderr, /No hay captura válida para absent-label\/mobile/);
  assert.match(result.stderr, /no existe/);
});

test('Factory mode keeps mobile filter, sidecars, digest and Playwright JSON reporter', () => {
  const staging = makeStaging();
  try {
    const env = factoryEnv(
      staging,
      'order-contract-ready-light,order-contract-ready-dark,order-contract-gaps',
    );
    const result = runPlaywright(
      [
        'test',
        'order-contract.spec.ts',
        '-g',
        'complete contract is launched in one action \\(light\\)',
        '--project=mobile',
        '--project=desktop',
      ],
      env,
    );
    assertOk(result, 'Factory order-contract capture');
    const entries = fs.readdirSync(staging).sort();
    assert.ok(entries.includes('order-contract-ready-light.png'));
    assert.ok(entries.includes('order-contract-ready-light.png.sha256'));
    assert.ok(!entries.includes('order-contract-ready-dark.png'));
    assert.ok(entries.some((entry) => /^criterion-tests-playwright-.*\.json$/.test(entry)));
    assert.ok(!entries.some((entry) => entry.endsWith('-desktop.png')));
    assert.ok(!entries.some((entry) => entry.endsWith('-mobile.png')));
    const digest = buildDigest(path.join(webRoot, 'dist'));
    assert.equal(
      fs.readFileSync(path.join(staging, 'order-contract-ready-light.png.sha256'), 'utf8'),
      digest,
    );
    assert.ok(fs.statSync(path.join(staging, 'order-contract-ready-light.png')).size > 0);
  } finally {
    cleanupStaging(staging);
  }
});

test('Factory fixtures enforce first two valid distinct labels, mobile filter and retry cleanup', () => {
  const labels = 'valid-one,invalid_slug,valid-one,valid-two,valid-third';
  const mobileStaging = makeStaging();
  const desktopStaging = makeStaging();
  try {
    const mobile = runPlaywright(
      [
        'test',
        '--config',
        'tests/integration/fixtures/playwright.config.ts',
        'factory-capture.spec.ts',
        '--project=mobile',
      ],
      factoryEnv(mobileStaging, labels),
    );
    assertOk(mobile, 'Factory fixture mobile');
    const mobileEntries = fs.readdirSync(mobileStaging).sort();
    for (const label of ['valid-one', 'valid-two']) {
      assert.ok(mobileEntries.includes(`${label}.png`));
      assert.ok(mobileEntries.includes(`${label}.png.sha256`));
    }
    assert.ok(!mobileEntries.includes('valid-third.png'));
    assert.ok(!mobileEntries.includes('invalid_slug.png'));
    assert.equal(
      mobileEntries.filter((entry) => entry.startsWith('valid-one.png')).length,
      2,
      'retry must not duplicate files',
    );
    assert.ok(mobileEntries.some((entry) => /^criterion-tests-playwright-.*\.json$/.test(entry)));

    const desktop = runPlaywright(
      [
        'test',
        '--config',
        'tests/integration/fixtures/playwright.config.ts',
        'factory-capture.spec.ts',
        '--project=desktop',
      ],
      factoryEnv(desktopStaging, labels),
    );
    assertOk(desktop, 'Factory fixture desktop');
    const desktopEntries = fs.readdirSync(desktopStaging).sort();
    assert.ok(!desktopEntries.some((entry) => entry.endsWith('.png') || entry.endsWith('.sha256')));
    assert.ok(desktopEntries.some((entry) => /^criterion-tests-playwright-.*\.json$/.test(entry)));
  } finally {
    cleanupStaging(mobileStaging);
    cleanupStaging(desktopStaging);
  }
});

test('Factory refuses to publish when buildDigest changes during verification', () => {
  const staging = makeStaging();
  try {
    const result = runPlaywright(
      [
        'test',
        '--config',
        'tests/integration/fixtures/playwright.config.ts',
        'factory-drift.spec.ts',
        '--project=mobile',
      ],
      factoryEnv(staging, 'drift-case'),
    );
    assertOk(result, 'Factory drift fixture');
    const entries = fs.readdirSync(staging);
    assert.ok(!entries.includes('drift-case.png'));
    assert.ok(!entries.includes('drift-case.png.sha256'));
    assert.ok(!fs.existsSync(path.join(webRoot, 'dist', 'drift-probe.txt')));
  } finally {
    cleanupStaging(staging);
  }
});
