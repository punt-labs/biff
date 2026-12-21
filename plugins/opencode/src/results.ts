import widthOf from 'string-width'
import type { Rows, Segment } from './footer.ts'

const labels: Record<string, string> = { K: 'Kind', MGR: 'Manager', S: 'Messages', P: 'Plan', NPUB: 'Npub' }
const glyphs = new Intl.Segmenter(undefined, { granularity: 'grapheme' })

// Keep prose readable, including unbroken addresses and wide grapheme clusters.
function wrap(text: string, width: number): string[] {
  if (widthOf(text) <= width) return [text]
  const lines: string[] = []
  let line = '', used = 0
  for (const { segment } of glyphs.segment(text)) {
    const size = widthOf(segment)
    if (used + size > width && line) {
      const space = line.lastIndexOf(' ')
      const cut = space > 0 && line.slice(0, space).trim() ? space + 1 : line.length
      lines.push(line.slice(0, cut))
      line = line.slice(cut)
      used = widthOf(line)
    }
    line += segment
    used += size
  }
  return [...lines, line]
}

// The daemon pads blank fields and continuation lines. Split at header cell
// positions, never at whitespace in dates, names or private message bodies.
function cells(line: string, starts: number[]): string[] {
  const values = starts.map((): string => '')
  let col = 0, x = 0
  // Match the daemon's per-code-point wcwidth when locating field boundaries.
  for (const char of line) {
    if (x >= starts[col + 1]) col++
    values[col] += char
    x += widthOf(char)
  }
  return values
}

function style(key: string, text: string): Segment {
  if (key === 'NAME' || key === 'FROM') return { text, bold: true }
  if (key === 'K' || key === 'S' || key === 'P') return { text, tone: text.trim() === '-' ? 'muted' : 'success' }
  if (['DATE', 'IDLE', 'LOGIN', 'LOGOUT', 'HOST'].includes(key)) return { text, tone: 'muted' }
  return { text }
}

export function resultRows(verb: string, text: string, width: number): Rows {
  const lines = text.replaceAll('\t', '    ').split('\n')
  const header = ['who', 'last', 'inbox', 'read'].includes(verb)
    ? lines.findIndex(line => /^(?:▶  |   )(?:NAME  |FROM  )/.test(line)) : -1
  const fields = header < 0 ? [] : [...lines[header].matchAll(/[A-Z]+/g)]
  const starts = fields.map(field => field.index - 3)
  const compact = fields.length > 0 && lines.slice(header).some(line => widthOf(line.trimEnd()) - 3 > width)
  const rows: Rows = []
  for (const [i, line] of lines.entries()) {
    if (!fields.length || i < header || !line.startsWith('   ') && i > header) {
      for (const part of wrap(line, width)) rows.push([{ text: part, bold: line.startsWith('▶  ') }])
    } else if (i === header) {
      if (!compact) rows.push([{ text: line.slice(3).trimEnd(), bold: true }])
    } else {
      const values = cells(line.slice(3).trimEnd(), starts)
      if (!compact) {
        rows.push(values.map((value, j): Segment => {
          const gap = j + 1 < fields.length ? starts[j + 1] - starts[j] - widthOf(value) : 0
          return style(fields[j][0], value + ' '.repeat(Math.max(0, gap)))
        }))
        continue
      }
      if (values[0].trim() && i > header + 1) rows.push([])
      let used = 0
      for (const [j, value] of values.entries()) {
        if (!value.trim()) continue
        const key = fields[j][0]
        const name = labels[key] ?? key[0] + key.slice(1).toLowerCase()
        const prefix = j && key !== 'MESSAGE' && key !== 'K' ? `${name}: ` : ''
        const parts = wrap(value.trimEnd(), Math.max(1, width - prefix.length))
        for (const [k, part] of parts.entries()) {
          const size = prefix.length + widthOf(part)
          const join = used && parts.length === 1 && key !== 'MESSAGE' && used + 2 + size <= width
          if (!join) { rows.push([]); used = 0 }
          rows[rows.length - 1].push({ text: (join ? '  ' : '') + (k ? ' '.repeat(prefix.length) : prefix), tone: 'muted' }, style(key, part))
          used += size + (join ? 2 : 0)
        }
      }
    }
  }
  return rows
}
