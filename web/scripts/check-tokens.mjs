import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { collectSourceFiles, scanContent } from './tokenScanner.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(__dirname, '..');
const srcDir = path.join(webRoot, 'src');
const stylesDir = path.join(srcDir, 'styles');

const files = collectSourceFiles(srcDir, [stylesDir]);
const allViolations = [];

for (const filePath of files) {
  const relPath = path.relative(webRoot, filePath);
  const content = fs.readFileSync(filePath, 'utf8');
  allViolations.push(...scanContent(content, relPath));
}

if (allViolations.length > 0) {
  for (const v of allViolations) {
    console.error(`${v.file}:${v.line} [${v.rule}] ${v.match}`);
  }
  process.exit(1);
}

console.log(`check-tokens: ${files.length} file(s) scanned, 0 violations.`);
