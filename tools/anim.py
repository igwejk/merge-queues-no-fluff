"""Tiny storyboard-to-GIF engine used for every merge queue animation.

A storyboard is a list of steps. Each step has a caption and one or more
queues; each queue has the base-branch history and a list of queue rows.
Progress bars are tweened between steps so CI visibly "runs".
"""
import copy, textwrap
from PIL import Image, ImageDraw
from common import font as F, ASSETS, BG, FG, MUTED, LINE, CARD, OK, BAD, ACC, WARN, GRAY, PAL
import os

W = 960


def pc(n):
    """Stable colour per PR number (#1.., #201.., #301.. all start at the first colour)."""
    return PAL[((n % 100) - 1) % len(PAL)]


def chip(d, x, y, w, h, col, text, fnt, fg=(255, 255, 255), r=6, outline=None):
    d.rounded_rectangle([x, y, x + w, y + h], r, fill=col, outline=outline, width=3 if outline else 1)
    tw = d.textlength(text, font=fnt)
    d.text((x + (w - tw) / 2, y + (h - fnt.size) / 2 - 1), text, fill=fg, font=fnt)


ST = {
    'run': (ACC, "CI running"), 'pass': (OK, "✔ checks passed"), 'fail': (BAD, "✘ checks failed"),
    'discard': (GRAY, "⊘ build discarded"), 'slot': (WARN, "waiting for a CI slot"),
    'removed': (BAD, "✘ removed from queue"), 'merged': (OK, "✔ merged"), 'pending': (GRAY, "no result yet"),
    'timeout': (BAD, "⏱ timed out"), 'batch': (OK, "✔ passed · awaiting batch"), 'queued': (MUTED, "queued"),
}
BAR_STATES = ('run', 'pass', 'fail', 'discard', 'timeout', 'pending', 'batch')


def lane(d, x, y, w, branch, commits):
    d.text((x, y - 9), branch, fill=FG, font=F(15, True))
    lx = x + max(70, d.textlength(branch, font=F(15, True)) + 16)
    d.line([lx, y, x + w, y], fill=FG, width=4)
    step = 62 if len(commits) <= 13 else max(40, int((w - 120) / len(commits)))
    for i, (lab, col) in enumerate(commits):
        cx = lx + 24 + i * step
        d.ellipse([cx - 11, y - 11, cx + 11, y + 11], fill=col, outline=BG, width=2)
        tw = d.textlength(lab, font=F(12)); d.text((cx - tw / 2, y + 14), lab, fill=MUTED, font=F(12))
    if commits:
        cx = lx + 24 + (len(commits) - 1) * step
        chip(d, cx - 22, y - 38, 44, 18, FG, "tip", F(11, True), r=9)


def qpanel(img, x, y, w, q, rh=50):
    d = ImageDraw.Draw(img)
    h = 46 + max(1, len(q['rows'])) * rh + 10
    d.rounded_rectangle([x, y, x + w, y + h], 12, fill=CARD, outline=LINE)
    d.text((x + 14, y + 12), q.get('title', f"Merge queue for {q['branch']}"), fill=FG, font=F(15, True))
    if 'conc' in q:
        t = q['conc'] if isinstance(q['conc'], str) else f"build concurrency: {q['conc']}"
        tw = d.textlength(t, font=F(13)); d.text((x + w - tw - 14, y + 14), t, fill=MUTED, font=F(13))
    if not q['rows']:
        d.text((x + 14, y + 52), "(empty)", fill=MUTED, font=F(13))
    for i, r in enumerate(q['rows']):
        ry = y + 44 + i * rh
        d.text((x + 14, ry + 12), f"{i + 1}.", fill=MUTED, font=F(14, True))
        chip(d, x + 40, ry + 6, 58, 26, pc(r['pr']), f"#{r['pr']}", F(14, True))
        gx = x + 112
        d.text((gx, ry + 11), "group:", fill=MUTED, font=F(12)); gx += 46
        for s in r.get('group', []):
            if isinstance(s, str):
                sw = d.textlength(s, font=F(12, True)) + 16; chip(d, gx, ry + 8, sw, 22, (87, 96, 106), s, F(12, True), r=4)
            else:
                sw = 40; chip(d, gx, ry + 8, sw, 22, pc(s), f"#{s}", F(12, True), r=4,
                               outline=(255, 196, 0) if s in r.get('glow', []) else None)
            gx += sw + 2
        bx = x + w - 345
        if r['st'] in BAR_STATES:
            d.rounded_rectangle([bx, ry + 12, bx + 120, ry + 24], 6, fill=(230, 234, 238))
            p = r.get('p', 0); col = ST[r['st']][0]
            if p > 0:
                d.rounded_rectangle([bx, ry + 12, bx + max(12, 120 * p), ry + 24], 6, fill=col)
        col, lab = ST[r['st']]
        if r['st'] == 'run':
            lab = f"CI running {int(r.get('p', 0) * 100)}%"
        lab = r.get('lab', lab)
        if r.get('fade'):
            ov = Image.new('RGBA', img.size, (0, 0, 0, 0)); od = ImageDraw.Draw(ov)
            od.rectangle([x + 6, ry + 2, x + w - 6, ry + rh - 6], fill=(246, 248, 250, 150)); img.alpha_composite(ov)
            d = ImageDraw.Draw(img)
        d.text((bx + 130, ry + 9), lab, fill=col, font=F(13, True))
        if r.get('hl'):
            d.rounded_rectangle([x + 6, ry + 2, x + w - 6, ry + rh - 6], 8, outline=r['hl'], width=3)
    return y + h


def render(title, s, k, n, H):
    img = Image.new('RGBA', (W, H), BG + (255,)); d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 46], fill=(13, 17, 23)); d.text((18, 12), title, fill=(255, 255, 255), font=F(18, True))
    t = f"Step {k}/{n}" + (f"  ·  {s['clock']}" if s.get('clock') else "")
    tw = d.textlength(t, font=F(13)); d.text((W - tw - 18, 16), t, fill=(200, 205, 210), font=F(13))
    y = 70
    for q in s['queues']:
        lane(d, 24, y + 16, W - 48, q['branch'], q['main']); y += 58
        y = qpanel(img, 20, y, W - 40, q, q.get('rh', 50)) + 16; d = ImageDraw.Draw(img)
    lines = textwrap.wrap(s['cap'], 92)
    ch = 24 + len(lines) * 22; cy = H - ch - 10
    d.rounded_rectangle([20, cy, W - 20, H - 10], 10, fill=(221, 244, 255), outline=ACC)
    for i, l in enumerate(lines):
        d.text((36, cy + 12 + i * 22), l, fill=FG, font=F(15))
    return img


def _tweenable(prev, cur):
    return (prev['st'] in ('run', 'pending') and cur['st'] in ('run', 'pass', 'fail', 'timeout', 'batch')
            and prev.get('group') == cur.get('group') and cur.get('p', 0) > prev.get('p', 0))


def build(name, title, steps, H=600):
    frames, durs, n = [], [], len(steps)
    for k, s in enumerate(steps):
        if k > 0:
            prev = steps[k - 1]
            maps = [{r['pr']: r for r in q['rows']} for q in prev['queues']]
            if any(r['pr'] in maps[qi] and _tweenable(maps[qi][r['pr']], r)
                   for qi, q in enumerate(s['queues']) if qi < len(maps) for r in q['rows']):
                for f in range(1, 8):
                    a = f / 8; st = copy.deepcopy(s)
                    for qi, q in enumerate(st['queues']):
                        for r in q['rows']:
                            pr = maps[qi].get(r['pr']) if qi < len(maps) else None
                            if pr and _tweenable(pr, r):
                                p0 = pr.get('p', 0); r['p'] = p0 + (r.get('p', 0) - p0) * a; r['st'] = 'run'
                                r.pop('lab', None); r.pop('hl', None); r.pop('fade', None)
                    frames.append(render(title, st, k + 1, n, H)); durs.append(110)
        frames.append(render(title, s, k + 1, n, H)); durs.append(min(6500, 2000 + len(s['cap']) * 33))
    durs[-1] = 7000
    pf = [f.convert('RGB').quantize(colors=128, method=Image.Quantize.MEDIANCUT) for f in frames]
    out = os.path.join(ASSETS, f"{name}.gif")
    pf[0].save(out, save_all=True, append_images=pf[1:], duration=durs, loop=0, disposal=1, optimize=True)
    # Poster frame (last step) is handy for print / PDF export.
    frames[-1].convert('RGB').save(os.path.join(ASSETS, f"{name}-poster.png"), optimize=True)
    return out
