"""Render the neofetch card from editable portraits and the profile's live data."""

from html import escape
from itertools import groupby
from pathlib import Path
from textwrap import wrap


PORTRAITS = Path(__file__).resolve().with_name('profile_portraits')
CARD_ASSETS = 'https://raw.githubusercontent.com/dwgx/DWGX/main/assets'
MONO = "ui-monospace,SFMono-Regular,Consolas,Liberation Mono,monospace"
THEMES = {
    'dark': {
        'bg': '#121824', 'halo': '#202541', 'line': '#303b50', 'text': '#f1f4f9',
        'dim': '#adbbcf', 'prompt': '#a9d5fb', 'accents': ('#c5aef9', '#f0bf87', '#8ddccc'),
        'ink': ('#7781aa', '#abb5d8', '#d9c3c6', '#f1ddcf', '#87bfb6', '#9aabe6', '#e5bf72'),
    },
    'light': {
        'bg': '#faf8f5', 'halo': '#eee9f3', 'line': '#dbd3e1', 'text': '#252d42',
        'dim': '#545c72', 'prompt': '#254b7b', 'accents': ('#69459c', '#8b551d', '#226c61'),
        'ink': ('#40365b', '#594766', '#724c62', '#885748', '#246f62', '#444b93', '#926320'),
    },
}
LAYOUTS = {
    'desktop': (914, 430, 357, 75, 126, 214),
    'tablet': (575, 388, 223, 58, 99, 190),
    'mobile': (384, 596, 22, 271, 315, 412),
}
POSITIONS = {
    'desktop': (33, 75, 4.90, 6.30),
    'tablet': (20, 107, 3.17, 4.08),
    'mobile': (85, 25, 3.73, 4.79),
}


def text(x, y, value, color, size, weight=400):
    return f'<text x="{x:g}" y="{y:g}" fill="{color}" font-size="{size}" font-weight="{weight}">{escape(value)}</text>'


def rule(x, y, width, theme):
    return f'<path d="M{x} {y}h{width}" stroke="{theme["line"]}"/>'


def portrait(mode, ink, position):
    art = (PORTRAITS / f'dwgx-{mode}-glyphs.txt').read_text(encoding='utf-8').splitlines()
    shades = (PORTRAITS / 'dwgx-tones.txt').read_text(encoding='ascii').splitlines()
    x, y, dx, dy = position
    result = [f'<g aria-hidden="true" font-family="Segoe UI Symbol,DejaVu Sans,monospace" font-size="{dx * 1.77:.2f}" font-weight="700">']
    for row, (glyphs, tones) in enumerate(zip(art, shades, strict=True)):
        spans = []
        samples = enumerate(zip(glyphs, tones[:len(glyphs)], strict=True))
        for (blank, shade), run in groupby(samples, lambda cell: (cell[1][0] == '⠀', cell[1][1])):
            if blank:
                continue
            cells = list(run)
            positions = ' '.join(f'{x + dx * col:.2f}' for col, _ in cells)
            characters = ''.join(glyph for _, (glyph, _) in cells)
            spans.append(f'<tspan x="{positions}" fill="{ink[int(shade)]}">{escape(characters)}</tspan>')
        result.append(f'<text y="{y + row * dy:.2f}">' + ''.join(spans) + '</text>')
    return [*result, '</g>']


def project_rows(profile):
    return [profile['flagship'], *profile['neofetch'].get('project', [])]


def fact(x, y, label, value, theme, font, columns, accent=None):
    advance = font * .602
    dots = '·' * max(0, columns - len(label) - 2)
    return [
        text(x, y, label, accent or theme['dim'], font, 600),
        text(x + advance * (len(label) + 1), y, dots, theme['dim'], font),
        text(x + advance * columns, y, value, theme['text'], font),
    ]


def render_svg(profile, ctx, mode, viewport):
    theme = THEMES[mode]
    width, height, x, heading, stats, work = LAYOUTS[viewport]
    compact = viewport != 'desktop'
    mobile = viewport == 'mobile'
    span = width - x - 22
    font = 15 if mobile else 14
    columns = 13 if compact else 18
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">',
        '<title id="title">dwgx@main — neofetch</title>',
        '<desc id="desc">Character portrait of dwgx beside public GitHub statistics and projects ORIGIN, VEX and WindsurfAPI.</desc>',
        '<defs>',
        f'<radialGradient id="paper" cx="{"50%" if mobile else "16%"}" cy="{"22%" if mobile else "46%"}" r="64%">',
        f'<stop stop-color="{theme["halo"]}"/><stop offset="1" stop-color="{theme["bg"]}"/>',
        '</radialGradient></defs>',
        f'<rect x=".5" y=".5" width="{width-1}" height="{height-1}" rx="13" fill="url(#paper)" stroke="{theme["line"]}"/>',
        *portrait(mode, theme['ink'], POSITIONS[viewport]),
        f'<g font-family="{MONO}">',
        text(x, heading, profile['prompt'], theme['prompt'], 25, 700),
        text(x + 173, heading, '$ neofetch', theme['dim'], 13),
        rule(x, heading + 17, span, theme),
    ]
    stats_rows = (
        ('Location', profile['identity']['from']),
        ('Time zone', 'JST · UTC+09:00' if profile['timezone'] == 'Asia/Tokyo' else profile['timezone']),
        ('Public repos', f'{ctx["public_repos"]:,}'),
        ('Total stars', f'{ctx["total_stars"]:,}'),
    )
    for i, (label, value) in enumerate(stats_rows):
        svg.extend(fact(x, stats + i * 20, label, value, theme, font, columns))
    svg.append(text(x, work, 'CURRENT WORK', theme['dim'], 12, 600))
    svg.append(rule(x + 108, work - 4, span - 108, theme))
    y = work + 28
    for accent, project in zip(theme['accents'], project_rows(profile), strict=True):
        title = project.get('card_title', project['title'])
        if compact:
            svg.append(text(x, y, project['name'], accent, font, 700))
            for line in wrap(title, width=38):
                y += 18
                svg.append(text(x, y, line, theme['text'], font - 1))
            if project.get('card_compact_detail'):
                y += 17
                svg.append(text(x, y, project['card_detail'], theme['dim'], font - 2))
            y += 22
        else:
            svg.extend(fact(x, y, project['name'], title, theme, font, columns, accent))
            if detail := project.get('card_detail'):
                svg.append(text(x + 151.7, y + 23, detail, theme['dim'], 13))
            y += 52
    if not compact:
        svg.append(rule(x, height - 39, span, theme))
        svg.append(text(x, height - 16, profile['identity']['note'], theme['dim'], 13))
    return '\n'.join([*svg, '</g>', '</svg>', ''])


def write_assets(profile, ctx, directory):
    for mode in THEMES:
        for viewport in LAYOUTS:
            name = f'profile-card-{viewport}-{mode}.svg'
            (directory / name).write_text(render_svg(profile, ctx, mode, viewport), encoding='utf-8')


def readme(profile):
    variants = []
    for width, viewport in ((820, 'mobile'), (1199, 'tablet')):
        src = f'{CARD_ASSETS}/profile-card-{viewport}'
        variants.append(f'  <source media="(max-width: {width}px) and (prefers-color-scheme: dark)" srcset="{src}-dark.svg" />')
        variants.append(f'  <source media="(max-width: {width}px)" srcset="{src}-light.svg" />')
    src = f'{CARD_ASSETS}/profile-card-desktop'
    variants.append(f'  <source media="(prefers-color-scheme: dark)" srcset="{src}-dark.svg" />')
    variants.append(f'  <img src="{src}-light.svg" width="100%" alt="dwgx, character portrait, public GitHub statistics, and current projects" />')
    destinations = []
    for project in project_rows(profile):
        name = escape(project.get('link_label', project['name']))
        if url := project.get('url'):
            name = f'<a href="{escape(url)}">{name}</a>'
        destinations.append(name)
    public_links = ' · '.join(destinations)
    return '\n'.join(['<picture>', *variants, '</picture>', '', public_links, '', '---', '', ''])
