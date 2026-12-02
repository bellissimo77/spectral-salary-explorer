import fs from 'node:fs/promises';
import { Workbook, SpreadsheetFile } from '@oai/artifact-tool';

// Python supplies the same cell definitions and snapshot used for the PDF.
const [modelPath, target, previewDir] = process.argv.slice(2);
const sheets = JSON.parse(await fs.readFile(modelPath, 'utf8'));
const workbook = Workbook.create();
for (const spec of sheets) workbook.worksheets.add(spec.name);

for (const spec of sheets) {
  const sheet = workbook.worksheets.getItem(spec.name);
  const width = spec.widths.length;
  const height = spec.rows.length;
  sheet.showGridLines = false;
  const used = sheet.getRangeByIndexes(0, 0, height, width);
  used.values = spec.rows.map(row => Array.from({length: width}, (_, i) => {
    const cell = row[i];
    if (typeof cell === 'object' && cell !== null) return null;
    return typeof cell === 'string' && cell.startsWith('=') ? "'" + cell : cell ?? null;
  }));
  used.format.font = {name: 'Arial', size: 10, color: '#1A2038'};
  used.format.verticalAlignment = 'center';
  used.format.rowHeight = spec.wrap_body ? 56 : 24;
  if (spec.wrap_body) used.format.wrapText = true;
  for (const [col, w] of spec.widths.entries()) {
    const range = sheet.getRangeByIndexes(0, col, height, 1);
    range.format.columnWidth = w;
  }
  for (const [address, format] of spec.formats) {
    sheet.getRange(address).format.numberFormat = format;
  }
  for (const [ri, row] of spec.rows.entries()) {
    for (const [ci, v] of row.entries()) {
      if (v !== null && typeof v === 'object') sheet.getCell(ri, ci).formulas = [[v.f]];
    }
  }
  for (const n of spec.headers) {
    const range = sheet.getRangeByIndexes(n-1, 0, 1, width);
    range.format.fill = '#1A2038';
    range.format.font = {name: 'Arial', size: 10, bold: true, color: '#FFFFFF'};
    range.format.wrapText = true;
    range.format.rowHeight = 34;
  }
  for (const n of spec.titles) {
    const cell = sheet.getCell(n-1, 0);
    cell.format.font = {name: 'Arial', size: 17, bold: true, color: '#1A2038'};
    cell.format.rowHeight = 35;
  }
  if (spec.freeze) sheet.freezePanes.freezeRows(spec.freeze);
}

workbook.recalculate();
await workbook.inspect({kind: 'region', sheetId: sheets[0].name, range: 'A5:J8', maxChars: 2000});
if (previewDir) {
  const preview = await workbook.render({
    sheetName: sheets[0].name, range: 'A1:J10', scale: 1, format: 'png'
  });
  await fs.writeFile(previewDir, new Uint8Array(await preview.arrayBuffer()));
}
await (await SpreadsheetFile.exportXlsx(workbook)).save(target);
