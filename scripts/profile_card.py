"""Render the neofetch card: ASCII portrait on the left, profile and live GitHub data on the right.

Text rows come from [neofetch] in profile.toml; numbers come from GitHub. Every row is
pinned to a column grid with textLength, so right edges line up whatever monospace font
the viewer has. A number that could not be fetched is left out, never shown as zero.
"""

import re
import urllib.error
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from unicodedata import east_asian_width


PORTRAITS = Path(__file__).resolve().with_name('profile_portraits')
CARD_ASSETS = 'https://raw.githubusercontent.com/dwgx/DWGX/main/assets'
MONO = "ui-monospace,SFMono-Regular,Consolas,'Liberation Mono',Menlo,monospace"
JST = timezone(timedelta(hours=9))

# GitHub's own surface and syntax colours, so the card sits in the page instead of on it.
THEMES = {
    'dark': {
        'bg': '#161b22', 'border': '#30363d', 'text': '#e6edf3', 'key': '#ffa657', 'value': '#a5d6ff',
        'dim': '#545d68', 'ink': '#c9d1d9',
    },
    'light': {
        'bg': '#f6f8fa', 'border': '#d0d7de', 'text': '#1f2328', 'key': '#953800', 'value': '#0a3069',
        'dim': '#aab3bd', 'ink': '#24292f',
    },
}

SIZE, ADVANCE, LINE = 13.4, 7.8, 19          # info text
ART_COLS, ART_W, ART_H, ART_SIZE = 66, 5.15, 11.35, 9.4   # portrait grid and cell
PAD = 16
LAYOUTS = {                                  # columns of info text, portrait beside it?
    'desktop': (62, True),
    'tablet': (62, False),
    'mobile': (52, False),
}
ACTIVITY_WEEKS = 40


# ---------------------------------------------------------------- data

def collect(login, token, graphql, repos, followers):
    """Extra numbers only the card needs. Any failure drops just that number."""
    stats = {'followers': followers or None}
    if token:
        try:
            user = graphql(
                'query($login:String!){user(login:$login){createdAt repositoriesContributedTo('
                'contributionTypes:[COMMIT,PULL_REQUEST,REPOSITORY]){totalCount}}}',
                {'login': login}, token)['user']
            stats['contributed'] = user['repositoriesContributedTo']['totalCount']
            start = date.fromisoformat(user['createdAt'][:10])
            stats['since'] = start.year
            windows, now = [], datetime.now(timezone.utc).date()
            while start <= now:              # the API allows at most one year per window
                end = min(start + timedelta(days=364), now)
                windows.append(f'w{len(windows)}:contributionsCollection(from:"{start}T00:00:00Z",'
                               f'to:"{end}T23:59:59Z"){{contributionCalendar{{totalContributions}}}}')
                start = end + timedelta(days=1)
            years = graphql('query($login:String!){user(login:$login){' + ' '.join(windows) + '}}',
                            {'login': login}, token)['user']
            stats['contributions'] = sum(w['contributionCalendar']['totalContributions'] for w in years.values())
        except (urllib.error.URLError, RuntimeError, TimeoutError, KeyError, TypeError, ValueError):
            pass
    pushed = [r for r in repos if not r.get('fork') and r.get('pushed_at') and r['name'].lower() != login.lower()]
    if pushed:                               # the profile repo itself is mostly bot commits
        newest = max(pushed, key=lambda r: r['pushed_at'])
        when = datetime.fromisoformat(newest['pushed_at'].replace('Z', '+00:00')).astimezone(JST)
        stats['last_push'] = f"{newest['name']} · {when:%m-%d %H:%M} JST"
    return stats


def fill(value, ctx):
    value = value.replace('{days}', str(ctx['uptime']))
    return re.sub(r'\{stars:([^}]+)\}', lambda m: f"{ctx['stars_map'].get(m[1], 0):,}", value)


def weekly(calendar):
    weeks = (calendar or {}).get('weeks') or []
    return [sum(d['contributionCount'] for d in w['contributionDays']) for w in weeks][-ACTIVITY_WEEKS:]


# ---------------------------------------------------------------- drawing

def cells(value):
    return sum(2 if east_asian_width(c) in 'WF' else 1 for c in value)


def line(x, y, spans, theme, weight=400):
    """One row on the column grid; spans are (text, colour key)."""
    width = sum(cells(t) for t, _ in spans) * ADVANCE
    body = ''.join(f'<tspan fill="{theme[c]}">{escape(t)}</tspan>' for t, c in spans if t)
    return (f'<text x="{x:g}" y="{y:g}" font-weight="{weight}" textLength="{width:.1f}" '
            f'lengthAdjust="spacingAndGlyphs" xml:space="preserve">{body}</text>')


def leader(key, value_width, width):
    """'. Key: ....... ' padded so that a value of value_width ends at column width."""
    dots = width - cells(key) - value_width - 5
    head = [('. ', 'dim')]
    for i, part in enumerate(key.split('.')):
        head += [('.', 'text')] * bool(i) + [(part, 'key')]
    return head + [(':', 'text'), (' ' + '.' * max(dots, 1) + ' ', 'dim')], dots


def rows_for(key, value, width):
    """One row, or two when the value does not fit beside its key."""
    spans, dots = leader(key, cells(value), width)
    if dots >= 1:
        return [spans + [(value, 'value')]]
    head, _ = leader(key, 0, width)
    return [head[:-1], [(' ' * (width - cells(value)), 'dim'), (value, 'value')]]


def stat_rows(ctx, width):
    card = ctx.get('card') or {}
    pairs = []
    contributed = card.get('contributed')
    repos = f"{ctx['public_repos']:,}" + (f' (+{contributed} contributed)' if contributed else '')
    pairs.append((('Repos', repos), ('Stars', f"{ctx['total_stars']:,}")))
    total = card.get('contributions')
    pairs.append((('Contributions', f"{total:,} since {card.get('since')}") if total else None,
                  ('Followers', f"{card['followers']:,}") if card.get('followers') else None))
    rows = []
    for left, right in pairs:
        if left and right and width >= 60:
            split = width - 22
            a, _ = leader(left[0], cells(left[1]), split)
            dots = max(19 - cells(right[0]) - cells(right[1]) - 3, 1)
            rows.append(a + [(left[1], 'value'), (' | ', 'dim'), (right[0], 'key'), (':', 'text'),
                             (' ' + '.' * dots + ' ', 'dim'), (right[1], 'value')])
        else:
            for item in filter(None, (left, right)):
                rows += rows_for(*item, width)
    return rows


def info(profile, ctx, theme, x, top, width):
    """Right-hand column. Returns (svg parts, height used)."""
    right = x + width * ADVANCE
    parts, y = [], top + SIZE

    def add(*items):
        parts.append(f'<g class="r" style="animation-delay:{len(parts) * 30}ms">{"".join(items)}</g>')

    def heading(title):
        start = x + (cells(title) + 1) * ADVANCE
        add(line(x, y, [(title, 'text')], theme, 700),
            f'<path d="M{start:.1f} {y - 4.5:g}H{right:.1f}" stroke="{theme["border"]}"/>')

    heading(profile['prompt'])
    y += LINE
    for section in profile['neofetch']['section']:
        if title := section.get('title'):
            y += LINE * .5
            heading(title)
            y += LINE
        for row in section['rows']:
            if not row:
                y += LINE * .5
                continue
            for spans in rows_for(row[0], fill(row[1], ctx), width):
                add(line(x, y, spans, theme))
                y += LINE

    y += LINE * .5
    heading('GitHub')
    y += LINE
    for spans in stat_rows(ctx, width):
        add(line(x, y, spans, theme))
        y += LINE

    if counts := weekly(ctx.get('calendar')):
        label = f'{len(counts)} weeks'
        head, _ = leader('Activity', width - 15 - cells(label), width)
        start = x + sum(cells(t) for t, _ in head) * ADVANCE
        end = right - (cells(label) + 1) * ADVANCE
        step = (end - start) / len(counts)
        peak = max(counts) or 1
        bars = []
        for i, n in enumerate(counts):
            h = 2 + 11 * (n / peak) ** .5 if n else 2
            bars.append(f'<rect x="{start + i * step:.1f}" y="{y + 1 - h:.1f}" width="{step - 1.6:.1f}" height="{h:.1f}" '
                        f'rx="1" fill="{theme["value"] if n else theme["dim"]}"/>')
        add(line(x, y, head, theme), *bars,
            line(right - cells(label) * ADVANCE, y, [(label, 'value')], theme))
        y += LINE

    if last := (ctx.get('card') or {}).get('last_push'):
        for spans in rows_for('Last.Push', last, width):
            add(line(x, y, spans, theme))
            y += LINE

    y += LINE * .6
    prompt = [(profile['prompt'], 'key'), (':', 'text'), ('~', 'value'), ('$ ', 'text'),
              (profile['neofetch'].get('closing', ''), 'text')]
    cursor = x + (sum(cells(t) for t, _ in prompt) + 1) * ADVANCE
    add(line(x, y, prompt, theme),
        f'<rect class="c" x="{cursor:.1f}" y="{y - 11:g}" width="7" height="14" fill="{theme["text"]}"/>')
    return parts, y + 4 - top


def portrait(theme, x, y):
    art = (PORTRAITS / 'dwgx.txt').read_text(encoding='ascii').splitlines()
    parts = [f'<g aria-hidden="true" font-size="{ART_SIZE}" fill="{theme["ink"]}">']
    for row, chars in enumerate(art):
        if chars:
            parts.append(f'<text class="r" style="animation-delay:{row * 22}ms" x="{x:g}" y="{y + ART_H * (row + .8):.2f}" '
                         f'textLength="{len(chars) * ART_W:.1f}" lengthAdjust="spacingAndGlyphs" xml:space="preserve">{escape(chars)}</text>')
    return [*parts, '</g>'], (ART_COLS * ART_W, len(art) * ART_H)


def render_svg(profile, ctx, mode, viewport):
    theme = THEMES[mode]
    columns, beside = LAYOUTS[viewport]
    text_w = columns * ADVANCE
    _, (art_w, art_h) = portrait(theme, 0, 0)
    _, info_h = info(profile, ctx, theme, 0, 0, columns)
    if beside:
        width = PAD + art_w + PAD + text_w + PAD + 4
        height = max(art_h, info_h) + PAD * 2
        art_at = (PAD, (height - art_h) / 2)
        info_at = (PAD * 2 + art_w, (height - info_h) / 2)
    else:
        width = text_w + PAD * 2
        height = art_h + info_h + PAD * 3
        art_at = ((width - art_w) / 2, PAD)
        info_at = (PAD, art_h + PAD * 2)
    art, _ = portrait(theme, *art_at)
    rows, _ = info(profile, ctx, theme, *info_at, columns)
    summary = 'Character portrait of dwgx. ' + ' '.join(
        f'{row[0]}: {fill(row[1], ctx)}.'
        for section in profile['neofetch']['section'] for row in section['rows'] if row)
    return '\n'.join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-labelledby="title desc">',
        f'<title id="title">{escape(profile["prompt"])} — neofetch</title>',
        f'<desc id="desc">{escape(summary)}</desc>',
        '<style>text{white-space:pre}.r{animation:in .3s ease-out both}.c{animation:blink 1.1s steps(1) infinite}'
        '@keyframes in{from{opacity:0}}@keyframes blink{50%{opacity:0}}'
        '@media(prefers-reduced-motion:reduce){.r,.c{animation:none}}</style>',
        f'<rect x=".5" y=".5" width="{width - 1:.0f}" height="{height - 1:.0f}" rx="10" fill="{theme["bg"]}" stroke="{theme["border"]}"/>',
        f'<g font-family="{MONO}" font-size="{SIZE}">',
        *art, *rows,
        '</g>', '</svg>', '',
    ])


def write_assets(profile, ctx, directory):
    for mode in THEMES:
        for viewport in LAYOUTS:
            name = f'profile-card-{viewport}-{mode}.svg'
            (directory / name).write_text(render_svg(profile, ctx, mode, viewport), encoding='utf-8')


def readme(profile):
    variants = []
    for width, viewport in ((543, 'mobile'), (1011, 'tablet')):
        src = f'{CARD_ASSETS}/profile-card-{viewport}'
        variants.append(f'  <source media="(max-width: {width}px) and (prefers-color-scheme: dark)" srcset="{src}-dark.svg" />')
        variants.append(f'  <source media="(max-width: {width}px)" srcset="{src}-light.svg" />')
    src = f'{CARD_ASSETS}/profile-card-desktop'
    variants.append(f'  <source media="(prefers-color-scheme: dark)" srcset="{src}-dark.svg" />')
    variants.append(f'  <img src="{src}-light.svg" width="100%" alt="dwgx: character portrait, setup, current projects, contact and GitHub statistics" />')
    links = ' · '.join(f'<a href="{escape(link["url"])}">{escape(link["label"])}</a>'
                       for link in profile['neofetch'].get('link', []))
    return '\n'.join(['<picture>', *variants, '</picture>', '', f'<p align="center"><sub>{links}</sub></p>', '', ''])
