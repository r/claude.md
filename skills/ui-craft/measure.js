// measure.js: checks a rendered page against the ui-craft floor. Run it IN the page, through the
// browser tool's script call, at 1440 and at 390 wide. It reads only; it returns one JSON string.
// A finding is a lead, not a verdict: look at the element before you change it.
// `clean` covers the lists only. `contrastSkipped` counts the text whose contrast it could not measure.
(() => {
  const out = { width: innerWidth, overflow: [], contrast: [], contrastSkipped: 0, smallText: 0, badText: [], longLines: [], truncated: [], headings: [], smallTargets: [], unnamed: [], fakeControls: [], forms: [], images: [], transitionAll: [], mobile: [] };
  const add = (list, item) => { if (list.length < 10 && !list.includes(item)) list.push(item); };
  const tag = (e) => (e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\s+/)[0] : '')).slice(0, 60);
  const shown = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0; };
  const ink = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), inks = {};
  const rgb = (c) => { // any CSS colour as [r, g, b, alpha]. rgb() is read as written; the browser paints the rest, oklch() and color() included
    if (!inks[c] && /^rgba?\(/.test(c)) { const m = c.match(/[\d.]+/g).map(Number); inks[c] = [m[0], m[1], m[2], m.length > 3 ? m[3] : 1]; }
    if (!inks[c]) { ink.clearRect(0, 0, 1, 1); ink.fillStyle = c; ink.fillRect(0, 0, 1, 1); const d = ink.getImageData(0, 0, 1, 1).data; inks[c] = [d[0], d[1], d[2], d[3] / 255]; }
    return inks[c];
  };
  const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  // what the browser paints where no element sets a background: near-black when the page's colour scheme is dark
  const css = getComputedStyle(document.documentElement).colorScheme, meta = document.querySelector('meta[name="color-scheme"]'), scheme = css !== 'normal' ? css : meta ? meta.content : '';
  const page = /dark/.test(scheme) && (!/light/.test(scheme) || matchMedia('(prefers-color-scheme: dark)').matches) ? [18, 18, 18] : [255, 255, 255];
  const background = (e) => { // the nearest opaque background colour; null when an image or gradient is in the way
    for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.backgroundImage !== 'none') return null;
      const c = rgb(s.backgroundColor);
      if (c[3] >= 0.99) return c;
      if (c[3] > 0.01) return null;
    }
    return page;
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
  // 2. every element: transition: all, a clickable thing that is not a control, cut-off text. Then its text: bad values, contrast, size, line length
  let seen = 0;
  for (const e of document.querySelectorAll('body *')) {
    if (seen > 1500) break;
    const s = getComputedStyle(e), ds = s.transitionDuration.split(', ');
    if (s.transitionProperty.split(', ').some((p, i) => p === 'all' && parseFloat(ds[i % ds.length]) > 0)) add(out.transitionAll, tag(e));
    if (!shown(e)) continue;
    if ((e.hasAttribute('onclick') || (s.cursor === 'pointer' && getComputedStyle(e.parentElement).cursor !== 'pointer')) && !e.matches('[role],[tabindex]') && !e.closest('a[href],button,input,select,textarea,label,summary,[role=button],[role=link],[role=tab],[role=menuitem],[role=option],[role=checkbox],[role=radio],[role=switch]')) add(out.fakeControls, tag(e));
    if (s.textOverflow === 'ellipsis' && s.overflowX !== 'visible' && e.scrollWidth > e.clientWidth + 1 && !e.closest('[title],[aria-describedby]')) add(out.truncated, tag(e) + ' "' + e.textContent.trim().slice(0, 30) + '"');
    const own = [...e.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim().length > 1).map((n) => n.textContent.trim()).join(' ');
    if (!own) continue;
    seen++;
    const bad = own.match(/\bNaN\b|\bundefined\b|\[object Object\]|Invalid Date/);
    if (bad) add(out.badText, tag(e) + ' "' + bad[0] + '"');
    const px = parseFloat(s.fontSize), fg = rgb(s.color), bg = background(e);
    if (px < 12) out.smallText++;
    if (bg && fg[3] >= 0.99) {
      const a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      const large = px >= 24 || (px >= 18.66 && +s.fontWeight >= 700);
      if (ratio < (large ? 3 : 4.5) && out.contrast.length < 10) out.contrast.push(tag(e) + ' ' + ratio.toFixed(2) + ':1 "' + own.slice(0, 30) + '"');
    } else out.contrastSkipped++; // over an image or a gradient, or see-through: judge it from the capture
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
  const narrow = innerWidth < 600, min = narrow ? 44 : 24;
  for (const e of document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,[role=button],[role=link],[tabindex]:not([tabindex="-1"])')) {
    if (!shown(e)) continue;
    const r = e.getBoundingClientRect(), inline = e.tagName === 'A' && getComputedStyle(e).display === 'inline';
    if (!inline && (r.height < min || r.width < min) && out.smallTargets.length < 10) out.smallTargets.push(tag(e) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height));
    const name = (e.getAttribute('aria-label') || e.getAttribute('title') || e.textContent || e.value || e.placeholder || (e.labels && e.labels[0] && e.labels[0].textContent) || (e.querySelector && e.querySelector('img[alt]') && e.querySelector('img[alt]').alt) || '').trim();
    if (!name && !e.getAttribute('aria-labelledby') && out.unnamed.length < 10) out.unnamed.push(tag(e));
  }
  for (const i of document.querySelectorAll('img:not([alt])')) if (shown(i) && out.unnamed.length < 10) out.unnamed.push(tag(i) + ' (no alt)');
  // 5. form fields: a label (a placeholder is not one), the type and autocomplete the value wants, 16 px text on a phone
  const wants = [[/(\b|_)otp|one.?time|passcode|verification.?code/, '', /one-time-code/], [/e-?mail/, 'email', /email|username/], [/phone|mobile|\btel\b/, 'tel', /tel/], [/password|passwd/, '', /current-password|new-password/]];
  for (const e of document.querySelectorAll('input:not([type=hidden],[type=submit],[type=button],[type=reset],[type=image]),select,textarea')) {
    if (!shown(e)) continue;
    const label = ((e.labels[0] || {}).textContent || '') + (e.getAttribute('aria-label') || ''), size = parseFloat(getComputedStyle(e).fontSize);
    if (!label.trim() && !e.getAttribute('aria-labelledby')) add(out.forms, tag(e) + ' no label');
    const about = [e.type, e.name, e.id, e.placeholder, label].join(' ').toLowerCase();
    const want = /^(text|email|tel|password|number|url)$/.test(e.type) && !/search|filter/.test(about) && wants.find((w) => w[0].test(about));
    const miss = want ? [want[1] && e.type !== want[1] ? 'type=' + want[1] : '', want[2].test(e.autocomplete) ? '' : 'autocomplete=' + want[2].source].filter(Boolean) : [];
    if (miss.length) add(out.forms, tag(e) + ' wants ' + miss.join(' and '));
    if (narrow && size < 16 && !/^(checkbox|radio|range|color|file)$/.test(e.type)) add(out.mobile, tag(e) + ' font ' + Math.round(size) + 'px, under 16');
  }
  const vp = (document.querySelector('meta[name=viewport]') || {}).content || '', max = /maximum-scale\s*=\s*([\d.]+)/.exec(vp);
  if (narrow && (/user-scalable\s*=\s*(no|0)/.test(vp) || (max && +max[1] < 2))) out.mobile.push('viewport meta blocks zoom: ' + vp.slice(0, 60));
  // 6. images: loaded, and with a size set so the page does not shift when they arrive
  for (const i of document.images) {
    const m = i.computedStyleMap && i.computedStyleMap();
    if (i.complete && !i.naturalWidth) add(out.images, tag(i) + ' failed to load');
    else if (shown(i) && getComputedStyle(i).aspectRatio === 'auto' && (!m || m.get('width').value === 'auto' || m.get('height').value === 'auto')) add(out.images, tag(i) + ' no size');
  }
  out.clean = !out.smallText && Object.values(out).every((v) => !Array.isArray(v) || !v.length);
  return JSON.stringify(out);
})();
