// @vitest-environment node
/// <reference types="node" />
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import {
  inspectPngFile,
  parseArgs,
  resetVisualDir,
  runVisualCapture,
  verifyCaptures,
} from '../../scripts/visual-capture.mjs';

const tempRoots: string[] = [];

function makeRoot(): string {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'visual-capture-'));
  tempRoots.push(root);
  return root;
}

function makePng(width: number, height: number): Buffer {
  const header = Buffer.alloc(33);
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(header, 0);
  header.writeUInt32BE(13, 8);
  header.write('IHDR', 12, 'ascii');
  header.writeUInt32BE(width, 16);
  header.writeUInt32BE(height, 20);
  header[24] = 8;
  header[25] = 6;
  return header;
}

function visualDir(root: string): string {
  return path.join(root, 'test-results', 'visual');
}

afterEach(() => {
  for (const root of tempRoots.splice(0)) {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

describe('parseArgs', () => {
  it('accepts one label in both projects', () => {
    const parsed = parseArgs([
      'order-contract.spec.ts',
      '--labels=order-contract-ready-light',
      '--project=mobile',
      '--project=desktop',
    ]);
    expect(parsed.ok).toBe(true);
    expect(parsed.labels).toEqual(['order-contract-ready-light']);
    expect(parsed.projects).toEqual(['mobile', 'desktop']);
    expect(parsed.combinations).toEqual([
      { label: 'order-contract-ready-light', project: 'mobile' },
      { label: 'order-contract-ready-light', project: 'desktop' },
    ]);
  });

  it('accepts two labels in one project and defaults to both projects for one label', () => {
    const twoLabels = parseArgs([
      'order-contract.spec.ts',
      '--labels=ready,gaps',
      '--project=desktop',
    ]);
    expect(twoLabels.ok).toBe(true);
    expect(twoLabels.combinations).toHaveLength(2);
    expect(twoLabels.combinations?.every((item) => item.project === 'desktop')).toBe(true);

    const defaults = parseArgs(['order-contract.spec.ts', '--labels=ready']);
    expect(defaults.ok).toBe(true);
    expect(defaults.projects).toEqual(['mobile', 'desktop']);
  });

  it('rejects invalid slugs, unknown projects and more than two combinations', () => {
    expect(parseArgs(['a.spec.ts', '--labels=Ready!']).ok).toBe(false);
    expect(parseArgs(['a.spec.ts', '--labels=ready', '--project=tablet']).ok).toBe(false);
    expect(
      parseArgs(['a.spec.ts', '--labels=one,two', '--project=mobile', '--project=desktop']).ok,
    ).toBe(false);
    expect(parseArgs(['a.spec.ts', '--labels=one,two,three', '--project=mobile']).ok).toBe(false);
    expect(parseArgs(['--labels=ready']).ok).toBe(false);
  });

  it('deduplicates labels and projects', () => {
    const parsed = parseArgs([
      'order-contract.spec.ts',
      '--labels=ready,ready',
      '--project=mobile',
      '--project=mobile',
    ]);
    expect(parsed.ok).toBe(true);
    expect(parsed.labels).toEqual(['ready']);
    expect(parsed.projects).toEqual(['mobile']);
    expect(parsed.combinations).toEqual([{ label: 'ready', project: 'mobile' }]);
  });
});

describe('resetVisualDir', () => {
  it('removes previous files and recreates a single flat directory', () => {
    const root = makeRoot();
    const dir = visualDir(root);
    fs.mkdirSync(path.join(dir, 'nested'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'old.png'), 'old');
    fs.writeFileSync(path.join(dir, 'nested', 'nested.png'), 'old');

    const returned = resetVisualDir(root);
    expect(returned).toBe(dir);
    expect(fs.lstatSync(dir).isDirectory()).toBe(true);
    expect(fs.readdirSync(dir)).toEqual([]);
  });

  it('unlinks a symlinked visual directory without touching its external target', () => {
    const root = makeRoot();
    const external = path.join(makeRoot(), 'external');
    fs.mkdirSync(external, { recursive: true });
    fs.writeFileSync(path.join(external, 'keep.txt'), 'keep');
    fs.mkdirSync(path.join(root, 'test-results'), { recursive: true });
    fs.symlinkSync(external, visualDir(root), 'dir');

    resetVisualDir(root);
    expect(fs.lstatSync(visualDir(root)).isSymbolicLink()).toBe(false);
    expect(fs.readdirSync(visualDir(root))).toEqual([]);
    expect(fs.readFileSync(path.join(external, 'keep.txt'), 'utf8')).toBe('keep');
  });

  it('refuses a symlinked test-results parent', () => {
    const root = makeRoot();
    const external = path.join(makeRoot(), 'external');
    fs.mkdirSync(external, { recursive: true });
    fs.writeFileSync(path.join(external, 'keep.txt'), 'keep');
    fs.symlinkSync(external, path.join(root, 'test-results'), 'dir');

    expect(() => resetVisualDir(root)).toThrow(/no es un directorio real/);
    expect(fs.readFileSync(path.join(external, 'keep.txt'), 'utf8')).toBe('keep');
  });
});

describe('verifyCaptures / inspectPngFile', () => {
  it('accepts valid PNG headers with expected dimensions for both projects', () => {
    const root = makeRoot();
    const dir = resetVisualDir(root);
    fs.writeFileSync(path.join(dir, 'ready-mobile.png'), makePng(375, 812));
    fs.writeFileSync(path.join(dir, 'ready-desktop.png'), makePng(1280, 800));

    const result = verifyCaptures(dir, [
      { label: 'ready', project: 'mobile' },
      { label: 'ready', project: 'desktop' },
    ]);
    expect(result.ok).toBe(true);
    expect(result.files.map((file) => [file.width, file.height])).toEqual([
      [375, 812],
      [1280, 800],
    ]);
  });

  it('rejects missing, empty, corrupt and wrongly sized captures', () => {
    const root = makeRoot();
    const dir = resetVisualDir(root);
    expect(inspectPngFile(path.join(dir, 'missing.png'))).toMatchObject({ ok: false, code: 'missing' });

    fs.writeFileSync(path.join(dir, 'empty-mobile.png'), '');
    expect(inspectPngFile(path.join(dir, 'empty-mobile.png'))).toMatchObject({
      ok: false,
      code: 'empty',
    });

    fs.writeFileSync(path.join(dir, 'corrupt-mobile.png'), 'not a png at all, definitely long enough');
    expect(inspectPngFile(path.join(dir, 'corrupt-mobile.png'))).toMatchObject({
      ok: false,
      code: 'corrupt',
    });

    fs.writeFileSync(path.join(dir, 'wrong-mobile.png'), makePng(1280, 800));
    const result = verifyCaptures(dir, [
      { label: 'missing', project: 'mobile' },
      { label: 'empty', project: 'mobile' },
      { label: 'corrupt', project: 'mobile' },
      { label: 'wrong', project: 'mobile' },
    ]);
    expect(result.ok).toBe(false);
    expect(result.errors).toHaveLength(4);
    expect(result.errors.join('\n')).toMatch(/no existe/);
    expect(result.errors.join('\n')).toMatch(/vacío/);
    expect(result.errors.join('\n')).toMatch(/cabecera PNG inválida/);
    expect(result.errors.join('\n')).toMatch(/Dimensiones inesperadas.*1280x800/);
  });

  it('rejects a capture older than the current run', () => {
    const root = makeRoot();
    const dir = resetVisualDir(root);
    const file = path.join(dir, 'ready-mobile.png');
    fs.writeFileSync(file, makePng(375, 812));
    const old = new Date(Date.now() - 60_000);
    fs.utimesSync(file, old, old);

    const result = verifyCaptures(dir, [{ label: 'ready', project: 'mobile' }], Date.now());
    expect(result.ok).toBe(false);
    expect(result.errors[0]).toMatch(/anterior a esta ejecución/);
  });
});

describe('runVisualCapture', () => {
  it('cleans the folder before validation even when arguments are invalid', () => {
    const root = makeRoot();
    const dir = visualDir(root);
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(path.join(dir, 'old.png'), makePng(375, 812));
    const messages: string[] = [];

    const code = runVisualCapture({
      webRoot: root,
      argv: ['order-contract.spec.ts', '--labels=not valid!', '--project=mobile'],
      stdout: () => undefined,
      stderr: (line) => messages.push(line),
      spawn: () => {
        throw new Error('no debe lanzar Playwright');
      },
    });

    expect(code).toBe(2);
    expect(fs.existsSync(dir)).toBe(true);
    expect(fs.readdirSync(dir)).toEqual([]);
    expect(messages.join('\n')).toMatch(/Etiqueta no válida/);
  });

  it('runs Playwright once with isolated Factory env and flat local captures', () => {
    const root = makeRoot();
    const calls: Array<{ command: string; args: string[]; options: object }> = [];
    const code = runVisualCapture({
      webRoot: root,
      argv: [
        'order-contract.spec.ts',
        '--labels=order-contract-ready-light',
        '--project=mobile',
        '--project=desktop',
      ],
      env: {
        PATH: process.env.PATH,
        COMPASS_ARTIFACTS_DIR: '/tmp/should-not-leak',
        COMPASS_EVIDENCE_LABELS: 'order-contract-ready-light',
      },
      stdout: () => undefined,
      stderr: () => undefined,
      spawn: (command, args, options) => {
        calls.push({ command, args, options });
        const dir = visualDir(root);
        fs.writeFileSync(path.join(dir, 'order-contract-ready-light-mobile.png'), makePng(375, 812));
        fs.writeFileSync(path.join(dir, 'order-contract-ready-light-desktop.png'), makePng(1280, 800));
        return { status: 0, signal: null, error: null };
      },
    });

    expect(code).toBe(0);
    expect(calls).toHaveLength(1);
    expect(calls[0].args).toEqual([
      'test',
      'order-contract.spec.ts',
      '--project=mobile',
      '--project=desktop',
    ]);
    const spawnEnv = (calls[0].options as { env: Record<string, string> }).env;
    expect(spawnEnv.COMPASS_ARTIFACTS_DIR).toBeUndefined();
    expect(spawnEnv.COMPASS_EVIDENCE_LABELS).toBeUndefined();
    expect(spawnEnv.KBAND_VISUAL_LABELS).toBe('order-contract-ready-light');
    const entries = fs.readdirSync(visualDir(root));
    expect(entries.sort()).toEqual([
      'order-contract-ready-light-desktop.png',
      'order-contract-ready-light-mobile.png',
    ]);
    expect(entries.some((entry) => entry.endsWith('.sha256') || entry.includes('criterion-tests'))).toBe(false);
  });

  it('returns non-zero when Playwright passes without the requested capture', () => {
    const root = makeRoot();
    const errors: string[] = [];
    const code = runVisualCapture({
      webRoot: root,
      argv: ['order-contract.spec.ts', '--labels=absent-label', '--project=mobile'],
      stdout: () => undefined,
      stderr: (line) => errors.push(line),
      spawn: () => ({ status: 0, signal: null, error: null }),
    });
    expect(code).not.toBe(0);
    expect(errors.join('\n')).toMatch(/No hay captura válida.*absent-label\/mobile.*no existe/);
  });

  it('returns non-zero for an empty, corrupt or wrongly sized PNG', () => {
    for (const [label, payload, expected] of [
      ['empty', Buffer.alloc(0), /vacío/],
      ['corrupt', Buffer.from('broken png payload with enough bytes to pass size'), /cabecera PNG inválida/],
      ['wrong-size', makePng(1280, 800), /Dimensiones inesperadas/],
    ] as const) {
      const root = makeRoot();
      const errors: string[] = [];
      const code = runVisualCapture({
        webRoot: root,
        argv: ['order-contract.spec.ts', `--labels=${label}`, '--project=mobile'],
        stdout: () => undefined,
        stderr: (line) => errors.push(line),
        spawn: () => {
          fs.writeFileSync(path.join(visualDir(root), `${label}-mobile.png`), payload);
          return { status: 0, signal: null, error: null };
        },
      });
      expect(code).not.toBe(0);
      expect(errors.join('\n')).toMatch(expected);
    }
  });

  it('keeps failing when Playwright fails even if a valid image exists', () => {
    const root = makeRoot();
    const errors: string[] = [];
    const code = runVisualCapture({
      webRoot: root,
      argv: ['order-contract.spec.ts', '--labels=ready', '--project=mobile'],
      stdout: () => undefined,
      stderr: (line) => errors.push(line),
      spawn: () => {
        fs.writeFileSync(path.join(visualDir(root), 'ready-mobile.png'), makePng(375, 812));
        return { status: 1, signal: null, error: null };
      },
    });
    expect(code).toBe(1);
    expect(errors.join('\n')).toMatch(/Playwright falló \(código 1\)/);
  });
});
