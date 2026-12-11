/* Выгрузка без библиотек: досье — Word (.doc) и PDF (печать браузера), цифры — Excel (.xls, XML Spreadsheet 2003) и PDF.
   Каждая выгрузка пишется в журнал аудита. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const FOOTER = 'Аналитический материал сформирован системой СЕРПІН, разработанной для АФМ РК. Содержит автоматические выводы — признаки и вероятности, а не установленные факты. Требует проверки уполномоченным сотрудником.';

  const DOC_CSS = `
    body { font-family: Arial, sans-serif; font-size: 11pt; color: #101828; line-height: 1.4; }
    h1 { font-size: 18pt; color: #1D1837; margin: 0 0 4pt; } h2 { font-size: 13pt; color: #1D1837; margin: 16pt 0 6pt; border-bottom: 1px solid #ccd; padding-bottom: 3pt; }
    h3 { font-size: 11pt; margin: 10pt 0 4pt; }
    table { border-collapse: collapse; width: 100%; margin: 4pt 0 8pt; } th, td { border: 1px solid #bbc3d0; padding: 4pt 6pt; text-align: left; vertical-align: top; font-size: 10pt; }
    th { background: #eef2f8; } .muted { color: #555; } .chip { border: 1px solid #99a; padding: 0 4pt; border-radius: 8pt; font-size: 9pt; }
    .quote { background: #eef7fc; padding: 4pt 6pt; margin: 3pt 0; } .meta { color: #555; font-size: 9pt; }
    .footer { margin-top: 18pt; border-top: 1px solid #ccd; padding-top: 6pt; color: #555; font-size: 9pt; }
    img { max-width: 100%; } a { color: #1F5FC4; }`;

  function documentHtml(title, body) {
    return `<!doctype html><html><head><meta charset="utf-8"><title>${S.esc(title)}</title><style>${DOC_CSS}</style></head>
      <body>${body}<div class="footer">${FOOTER}<br>Сформировано: ${S.fmtDT(new Date())} · ${S.esc(S.session?.email || '')}</div></body></html>`;
  }

  function download(name, blob) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
  }
  const safeName = s => String(s || 'serpin').replace(/[\\/:*?"<>|]+/g, ' ').trim().slice(0, 80);

  /** Досье в Word: HTML с разметкой Office — Word открывает его как документ и даёт сохранить в .docx. */
  function exportWord(title, body, audit) {
    const html = `<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40">
      <head><meta charset="utf-8"><title>${S.esc(title)}</title><!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View><w:Zoom>100</w:Zoom></w:WordDocument></xml><![endif]-->
      <style>@page { size: 21cm 29.7cm; margin: 2cm 1.5cm; } ${DOC_CSS}</style></head>
      <body>${body}<div class="footer">${FOOTER}<br>Сформировано: ${S.fmtDT(new Date())} · ${S.esc(S.session?.email || '')}</div></body></html>`;
    download(safeName(title) + '.doc', new Blob(['﻿', html], { type: 'application/msword' }));
    if (audit) S.logAction('export_word', `Word: ${title}`, audit.id, audit.table);
  }

  /** PDF: отдельное окно с документом и печать — в окне печати выбрать «Сохранить как PDF». */
  function exportPdf(title, body, audit) {
    const w = window.open('', '_blank');
    if (!w) { S.toast('Браузер заблокировал окно печати — разрешите всплывающие окна для этого сайта', true); return; }
    w.document.write(documentHtml(title, body).replace('</style>', '@page { size: A4; margin: 15mm; } @media print { a { color: #000; } }</style>'));
    w.document.close();
    let printed = false;
    const go = () => { if (printed) return; printed = true; try { w.focus(); w.print(); } catch { /* окно закрыто */ } };
    w.onload = () => setTimeout(go, 300);
    setTimeout(go, 1500);  // если onload уже прошёл
    if (audit) S.logAction('export_pdf', `PDF: ${title}`, audit.id, audit.table);
  }

  /** Excel: несколько листов, числа — числами. sheets: [{ name, header: [...], rows: [[...], ...] }] */
  function exportExcel(title, sheets, audit) {
    const x = v => String(v ?? '').replace(/[<>&"]/g, c => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;' }[c])).replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, '');
    const cell = v => (typeof v === 'number' && Number.isFinite(v) ? `<Cell><Data ss:Type="Number">${v}</Data></Cell>` : `<Cell><Data ss:Type="String">${x(v)}</Data></Cell>`);
    const ws = sheets.map(s => `<Worksheet ss:Name="${x(s.name).slice(0, 31)}"><Table>
      <Row>${s.header.map(h => `<Cell ss:StyleID="h"><Data ss:Type="String">${x(h)}</Data></Cell>`).join('')}</Row>
      ${s.rows.map(r => `<Row>${r.map(cell).join('')}</Row>`).join('')}</Table></Worksheet>`).join('');
    const xml = `<?xml version="1.0" encoding="UTF-8"?><?mso-application progid="Excel.Sheet"?>
      <Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
      <Styles><Style ss:ID="h"><Font ss:Bold="1"/><Interior ss:Color="#EEF2F8" ss:Pattern="Solid"/></Style></Styles>${ws}
      <Worksheet ss:Name="О выгрузке"><Table><Row><Cell><Data ss:Type="String">${x(FOOTER)}</Data></Cell></Row>
      <Row><Cell><Data ss:Type="String">Сформировано: ${x(S.fmtDT(new Date()))} · ${x(S.session?.email || '')}</Data></Cell></Row></Table></Worksheet></Workbook>`;
    download(safeName(title) + '.xls', new Blob([xml], { type: 'application/vnd.ms-excel' }));
    if (audit) S.logAction('export_excel', `Excel: ${title}`, audit.id, audit.table);
  }

  /** Цифры в PDF: те же листы, что для Excel, — таблицами. */
  function sheetsPdf(title, sheets, audit) {
    const body = `<h1>${S.esc(title)}</h1>` + sheets.map(s => `<h2>${S.esc(s.name)}</h2><table><tr>${s.header.map(h => `<th>${S.esc(h)}</th>`).join('')}</tr>
      ${s.rows.map(r => `<tr>${r.map(v => `<td>${S.esc(typeof v === 'number' ? v.toLocaleString('ru-RU') : v)}</td>`).join('')}</tr>`).join('')}</table>`).join('');
    exportPdf(title, body, audit);
  }

  Object.assign(S, { exportWord, exportPdf, exportExcel, sheetsPdf, FOOTER });
})();
