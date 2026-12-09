"""Build the offline seminar files from the slide sources.

    python seminar/build_offline.py

Reads   seminar/source/ (deck.json, deck.css, slides/*.html), seminar/images/, seminar/fonts/
Writes  seminar/Sheet_Metal_Feature_Recognition_Seminar.html   one self-contained file: open it in any
                                                               browser, no internet needed
        seminar/Speaker_Notes.md                               the notes of every slide

For the PDF, run  node seminar/make_pdf.cjs  afterwards (needs Playwright).
"""
import base64
import html
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "source"
OUT_HTML = HERE / "Sheet_Metal_Feature_Recognition_Seminar.html"
OUT_NOTES = HERE / "Speaker_Notes.md"

# image ids used in the slide sources -> files in seminar/images
BLOBS = {
    "4992d9ea99f90f468df51a958640511a": "webapp.jpg",
    "064a27d6d81148635b2c8c0b84f75381": "l_bracket.jpg",
    "3a79218d4416e92a6a959ed33f9f4502": "u_channel.jpg",
    "e81f27444faa35fab21db4323243f284": "u_channel_bend.jpg",
    "d42125145f020db2b16cd6d5019482e0": "flat_plate_csk.jpg",
    "8b7aebcb69cd84d6d284203303bf9d71": "z_bracket_offset.jpg",
    "2eab01f201771b141440fd744033564f": "mixed_collar.jpg",
    "65cacd18dcf7372115541def6c8585d4": "hem.jpg",
    "ab039a8eedbed9e35e7f7ed6a39494d7": "drawn_cup.jpg",
}

ARROW = ('<svg viewBox="0 0 100 50" preserveAspectRatio="none" style="{style}" aria-hidden="true">'
         '<path d="M0 16 H64 V0 L100 25 L64 50 V34 H0 Z" fill="{color}"/></svg>')
GRAD_CAP = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round" style="{style}; flex:none;" aria-hidden="true">'
            '<path d="M21.42 10.922a1 1 0 0 0-.019-1.838L12.83 5.18a2 2 0 0 0-1.66 0L2.6 9.08a1 1 0 0 0 0 1.832'
            'l8.57 3.908a2 2 0 0 0 1.66 0z"/><path d="M22 10v6"/><path d="M6 12.5V16a6 3 0 0 0 12 0v-3.5"/></svg>')

BASE_CSS = """
* { margin: 0; padding: 0; box-sizing: border-box; }
html, body { height: 100%; }
body { background: #0E141D; overflow: hidden; -webkit-font-smoothing: antialiased; }
b, strong { font-weight: 700; }
img { display: block; }
table { border-collapse: collapse; }
th, td { border: 1.5px solid #DAD6CC; padding: 7px 14px; text-align: left; vertical-align: top; line-height: 1.4; }
th { background: #EBE8E0; font-weight: 600; }
.deck { counter-reset: page; }
.frame { position: absolute; left: 50%; top: 50%; width: 1920px; height: 1080px; transform-origin: center center; }
section { position: absolute; inset: 0; width: 1920px; height: 1080px; overflow: hidden; visibility: hidden; }
section.active { visibility: visible; }
section > aside { display: none; }
.ui { position: fixed; right: 16px; bottom: 12px; font: 14px/1.4 Inter, Arial, sans-serif; color: #9AA6B6;
      display: flex; gap: 14px; align-items: center; user-select: none; z-index: 5; }
.ui button { background: #1E2A3A; color: #DCE3EC; border: 1px solid #33435A; border-radius: 6px; padding: 4px 10px;
             font: inherit; cursor: pointer; }
.notes { position: fixed; left: 0; right: 0; bottom: 0; height: 32vh; background: #131C28; color: #E4EAF2;
         border-top: 1px solid #2B3A50; padding: 18px 28px 44px; overflow: auto; display: none;
         font: 19px/1.55 Inter, Arial, sans-serif; z-index: 4; }
.notes h4 { font: 600 13px/1.4 Inter, Arial, sans-serif; letter-spacing: 2px; color: #F29A45; margin-bottom: 8px; }
.notes .next { color: #8D9AAB; font-size: 15px; margin-top: 12px; }
body.with-notes .notes { display: block; }
.help { position: fixed; inset: 0; display: none; align-items: center; justify-content: center; z-index: 6;
        background: rgba(8, 12, 18, 0.82); color: #E4EAF2; font: 18px/1.8 Inter, Arial, sans-serif; }
.help.on { display: flex; }
.help kbd { display: inline-block; min-width: 34px; text-align: center; background: #1E2A3A; border: 1px solid #33435A;
            border-radius: 5px; padding: 0 8px; margin-right: 10px; font: 600 15px/1.7 'JetBrains Mono', monospace; }
@media print {
  @page { size: 1920px 1080px; margin: 0; }
  html, body { height: auto; overflow: visible; background: none; }
  .frame { position: static; transform: none !important; width: 1920px; height: auto; }
  section { position: relative; visibility: visible; break-after: page; page-break-after: always; }
  .ui, .notes, .help { display: none !important; }
}
"""

VIEWER_JS = """
(function () {
  const slides = Array.from(document.querySelectorAll('.frame > section'));
  const frame = document.querySelector('.frame');
  const counter = document.getElementById('counter');
  const notes = document.getElementById('notes');
  const help = document.getElementById('help');
  let i = 0;
  function fit() {
    const notesH = document.body.classList.contains('with-notes') ? notes.offsetHeight : 0;
    const w = window.innerWidth, h = window.innerHeight - notesH;
    const s = Math.min(w / 1920, h / 1080);
    frame.style.top = (h / 2) + 'px';
    frame.style.transform = 'translate(-50%, -50%) scale(' + s + ')';
  }
  function title(k) {
    const el = slides[k] && slides[k].querySelector('h1, h2');
    return el ? el.textContent.trim() : '';
  }
  function show(k) {
    i = Math.max(0, Math.min(slides.length - 1, k));
    slides.forEach((s, n) => s.classList.toggle('active', n === i));
    counter.textContent = (i + 1) + ' / ' + slides.length;
    const aside = slides[i].querySelector('aside');
    notes.innerHTML = '<h4>SLIDE ' + (i + 1) + ' · ' + escapeHtml(title(i)).toUpperCase() + '</h4>' +
      '<p>' + (aside ? escapeHtml(aside.textContent.trim()) : '(no notes)') + '</p>' +
      (i + 1 < slides.length ? '<p class="next">Next: ' + escapeHtml(title(i + 1)) + '</p>' : '');
    if (location.hash !== '#' + (i + 1)) history.replaceState(null, '', '#' + (i + 1));
  }
  function escapeHtml(t) { const d = document.createElement('div'); d.textContent = t; return d.innerHTML; }
  function toggleNotes() { document.body.classList.toggle('with-notes'); fit(); }
  function fullscreen() {
    if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen();
  }
  document.addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    if (help.classList.contains('on') && k !== '?') { help.classList.remove('on'); if (k === 'Escape') return; }
    if (['ArrowRight', 'ArrowDown', 'PageDown', ' ', 'Enter'].includes(k)) { show(i + 1); e.preventDefault(); }
    else if (['ArrowLeft', 'ArrowUp', 'PageUp', 'Backspace'].includes(k)) { show(i - 1); e.preventDefault(); }
    else if (k === 'Home') show(0);
    else if (k === 'End') show(slides.length - 1);
    else if (k === 'n' || k === 'N') toggleNotes();
    else if (k === 'f' || k === 'F') fullscreen();
    else if (k === '?' || k === 'h' || k === 'H') help.classList.toggle('on');
  });
  document.getElementById('prev').onclick = () => show(i - 1);
  document.getElementById('next').onclick = () => show(i + 1);
  document.getElementById('notesBtn').onclick = toggleNotes;
  document.getElementById('helpBtn').onclick = () => help.classList.toggle('on');
  help.onclick = () => help.classList.remove('on');
  let x0 = null;
  document.addEventListener('touchstart', (e) => { x0 = e.touches[0].clientX; }, { passive: true });
  document.addEventListener('touchend', (e) => {
    if (x0 === null) return;
    const dx = e.changedTouches[0].clientX - x0;
    if (Math.abs(dx) > 40) show(i + (dx < 0 ? 1 : -1));
    x0 = null;
  });
  window.addEventListener('resize', fit);
  window.addEventListener('hashchange', () => show(parseInt(location.hash.slice(1), 10) - 1 || 0));
  fit();
  show((parseInt(location.hash.slice(1), 10) || 1) - 1);
})();
"""


def data_uri(path, mime):
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()


def inline_fonts():
    css = (HERE / "fonts" / "fonts.css").read_text()
    return re.sub(r"url\(\./([^)]+\.woff2)\)", lambda m: f"url({data_uri(HERE / 'fonts' / m.group(1), 'font/woff2')})", css)


def style_attr(tag):
    m = re.search(r'style="([^"]*)"', tag)
    return m.group(1) if m else ""


def convert_slide(text):
    def blob(m):
        name = BLOBS.get(m.group(1))
        if not name:
            raise SystemExit(f"unknown image id {m.group(1)}: add it to BLOBS")
        return data_uri(HERE / "images" / name, "image/jpeg")
    text = re.sub(r"/_blob/([0-9a-f]{32})", blob, text)

    def shape(m):
        style = style_attr(m.group(0))
        color = re.search(r"background:\s*([^;]+)", style)
        style = re.sub(r"background:\s*[^;]+;?", "", style)
        return ARROW.format(style=style, color=color.group(1).strip() if color else "#E8892B")
    text = re.sub(r'<x-shape kind="arrow-right"[^>]*>\s*</x-shape>', shape, text)
    text = re.sub(r'<x-icon name="GraduationCap"[^>]*>\s*</x-icon>', lambda m: GRAD_CAP.format(style=style_attr(m.group(0))), text)
    if re.search(r"<x-[a-z]", text):
        raise SystemExit("a slide uses a component this script does not convert: " + re.search(r"<x-[a-z-]+", text).group(0))
    return text


def plain(fragment):
    t = re.sub(r"<br\s*/?>", " ", fragment)
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def main():
    deck = json.loads((SRC / "deck.json").read_text())
    title = deck["title"]
    slides = [(sid, (SRC / "slides" / f"{sid}.html").read_text()) for sid in deck["order"]]

    body = "\n".join(convert_slide(t) for _, t in slides)
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
{inline_fonts()}
</style>
<style>
{(SRC / "deck.css").read_text()}
</style>
<style>
{BASE_CSS}
</style>
</head>
<body>
<div class="deck"><div class="frame">
{body}
</div></div>
<div class="notes" id="notes"></div>
<div class="ui"><span id="counter"></span><button id="prev" title="Previous (←)">←</button><button id="next" title="Next (→)">→</button><button id="notesBtn" title="Speaker notes (N)">Notes</button><button id="helpBtn" title="Keys (?)">?</button></div>
<div class="help" id="help"><div>
<p><kbd>→</kbd>next slide (also Space, Page Down, swipe)</p>
<p><kbd>←</kbd>previous slide</p>
<p><kbd>N</kbd>show or hide speaker notes</p>
<p><kbd>F</kbd>full screen</p>
<p><kbd>Home</kbd>first slide · <kbd>End</kbd>last slide</p>
<p style="margin-top:14px; color:#9AA6B6;">Print to PDF from the browser for one page per slide.</p>
</div></div>
<script>
{VIEWER_JS}
</script>
</body>
</html>
"""
    OUT_HTML.write_text(doc)

    lines = [f"# {title}: speaker notes", "",
             f"{len(slides)} slides. Part numbers follow the agenda.", ""]
    for n, (sid, t) in enumerate(slides, 1):
        head = re.search(r"<h[12][^>]*>(.*?)</h[12]>", t, re.S)
        note = re.search(r"<aside>(.*?)</aside>", t, re.S)
        lines += [f"## {n}. {plain(head.group(1)) if head else sid}", "",
                  plain(note.group(1)) if note else "(no notes)", ""]
    OUT_NOTES.write_text("\n".join(lines))
    print(f"wrote {OUT_HTML.name} ({OUT_HTML.stat().st_size // 1024} KB, {len(slides)} slides) and {OUT_NOTES.name}")


if __name__ == "__main__":
    main()
