import { describe, expect, it } from 'vitest';
import { scanContent } from '../../scripts/tokenScanner.mjs';

describe('tokenScanner', () => {
  it('flags hex colors, rgb/rgba/hsl, and arbitrary px values in string/className contexts', () => {
    const source = [
      'export function Bad() {',
      '  const color = "#fff";',
      '  const bg = "bg-[#0a0a0a] text-[13px] border-[1.5px]";',
      '  const fn = "rgb(0, 0, 0) rgba(0, 0, 0, 0.5) hsl(0, 0%, 100%)";',
      '  return <div className="p-[2px]" data-x={color + bg + fn} />;',
      '}',
    ].join('\n');

    const violations = scanContent(source, 'src/Bad.tsx');
    expect(violations.map((v) => v.line)).toEqual([2, 3, 3, 3, 4, 4, 4, 5]);
  });

  it('allows clean token classes and // tokens-ok opt-out', () => {
    const source = [
      '// comment with #ffffff and [12px] and rgb(1, 2, 3)',
      'export function Good() {',
      '  const ok = "#123456"; // tokens-ok',
      '  return <div className="bg-surface text-text-primary border-b border-border-subtle">{ok}</div>;',
      '}',
    ].join('\n');

    const violations = scanContent(source, 'src/Good.tsx');
    expect(violations).toEqual([]);
  });
});
