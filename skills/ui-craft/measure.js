// measure.js: checks a rendered page against the ui-craft floor. Run it IN the page, through the
// browser tool's script call, at 1440 and at 390 wide. It reads only; it returns one JSON string.
// A finding is a lead, not a verdict: look at the element before you change it.
(() => {
  const out = { width: innerWidth, overflow: [], contrast: [], smallText: 0, longLines: [], headings: [], smallTargets: [], unnamed: [] };
  const tag = (e) => (e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\s+/)[0] : '')).slice(0, 60);
  const shown = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0; };
  const rgb = (c) => { const m = c.match(/[\d.]+/g); return m ? m.map(Number) : null; };
  const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const background = (e) => { // the nearest opaque background colour; null when an image or gradient is in the way
    for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.backgroundImage !== 'none') return null;
      const c = rgb(s.backgroundColor);
      if (c && (c.length < 4 || c[3] >= 0.99)) return c;
      if (c && c[3] > 0.01) return null;
    }
    return [255, 255, 255];
  };
  // 1. horizontal overflow
  if (document.documentElement.scrollWidth > innerWidth + 1) {
    for (const e of document.querySelectorAll('body *')) {
      if (out.overflow.length >= 6) break;
      const r = e.getBoundingClientRect();
      if (shown(e) && r.right > innerWidth + 1 && r.width <= innerWidth * 3) out.overflow.push(tag(e) + ' right=' + Math.round(r.right));
    }
    if (!out.overflow.length) out.overflow.push('document is ' + document.documentElement.scrollWidth + ' wide');
  }
  // 2. text: contrast, size, line length
  let seen = 0;
  for (const e of document.querySelectorAll('body *')) {
    if (seen > 1500) break;
    const own = [...e.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim().length > 1).map((n) => n.textContent.trim()).join(' ');
    if (!own || !shown(e)) continue;
    seen++;
    const s = getComputedStyle(e), px = parseFloat(s.fontSize), fg = rgb(s.color), bg = background(e);
    if (px < 12) out.smallText++;
    if (fg && bg && (fg.length < 4 || fg[3] >= 0.99)) {
      const a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      const large = px >= 24 || (px >= 18.66 && +s.fontWeight >= 700);
      if (ratio < (large ? 3 : 4.5) && out.contrast.length < 10) out.contrast.push(tag(e) + ' ' + ratio.toFixed(2) + ':1 "' + own.slice(0, 30) + '"');
    }
    if (own.length > 240 && /^(p|li|dd|blockquote|td)$/i.test(e.tagName)) {
      const lines = Math.max(1, Math.round(e.getBoundingClientRect().height / (parseFloat(s.lineHeight) || px * 1.4)));
      const per = Math.round(e.textContent.trim().length / lines);
      if (per > 85 && out.longLines.length < 6) out.longLines.push(tag(e) + ' ~' + per + ' chars per line');
    }
  }
  // 3. heading order
  const hs = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6')].filter(shown).map((h) => +h.tagName[1]);
  if (hs.filter((n) => n === 1).length !== 1) out.headings.push(hs.filter((n) => n === 1).length + ' h1 elements');
  hs.forEach((n, i) => { if (i && n > hs[i - 1] + 1 && out.headings.length < 6) out.headings.push('h' + hs[i - 1] + ' then h' + n); });
  // 4. controls: size on a touch width, and a name
  const min = innerWidth < 600 ? 44 : 24;
  for (const e of document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,[role=button],[role=link],[tabindex]:not([tabindex="-1"])')) {
    if (!shown(e)) continue;
    const r = e.getBoundingClientRect(), inline = e.tagName === 'A' && getComputedStyle(e).display === 'inline';
    if (!inline && (r.height < min || r.width < min) && out.smallTargets.length < 10) out.smallTargets.push(tag(e) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height));
    const name = (e.getAttribute('aria-label') || e.getAttribute('title') || e.textContent || e.value || e.placeholder || (e.labels && e.labels[0] && e.labels[0].textContent) || (e.querySelector && e.querySelector('img[alt]') && e.querySelector('img[alt]').alt) || '').trim();
    if (!name && !e.getAttribute('aria-labelledby') && out.unnamed.length < 10) out.unnamed.push(tag(e));
  }
  for (const i of document.querySelectorAll('img:not([alt])')) if (shown(i) && out.unnamed.length < 10) out.unnamed.push(tag(i) + ' (no alt)');
  out.clean = !out.overflow.length && !out.contrast.length && !out.smallText && !out.longLines.length && !out.headings.length && !out.smallTargets.length && !out.unnamed.length;
  return JSON.stringify(out);
})();
