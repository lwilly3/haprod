"""Declarative motion catalogue and document facade.

Layout, theme, speech timing and GSAP choreography are independent. Models can select only bounded
parameters; preview and export use the same document and the same seekable timeline.
"""
import html
import json
import re
from pathlib import Path

from . import motion_layouts, motion_presets, motion_theme, motion_timing, short_design

VERSION = 3
CATALOG = {
    'flow': ('Cause → effet', 'Cause → effect', 'Expliquer un mécanisme et ses conséquences.', 'Explain a mechanism and its consequences.', 3),
    'steps': ('Étapes', 'Steps', 'Décomposer une procédure dans son ordre réel.', 'Show a procedure in its actual order.', 3),
    'comparison': ('Comparaison', 'Comparison', 'Mettre deux situations en regard.', 'Compare two explicit situations.', 2),
    'timeline': ('Chronologie', 'Timeline', 'Raconter une évolution dans le temps.', 'Show events in real time order.', 3),
    'keywords': ('Mots clés', 'Keywords', 'Souligner quelques idées courtes.', 'Emphasize a few short ideas.', 3),
    'spotlight': ('Mise en lumière', 'Spotlight', 'Isoler une idée ou une question finale.', 'Focus on one idea or closing question.', 3),
    'orbit': ('Carte d’idées', 'Idea map', 'Relier des facteurs à un sujet central, sans flèches causales.', 'Connect factors to a central topic without causal arrows.', 3),
    'metric': ('Chiffre clé', 'Key metric', 'Révéler une valeur dite et sourcée, avec son unité et ses réserves.', 'Reveal a spoken, sourced value with its unit and qualifiers; never invent a gauge.', 1),
    'split': ('Contraste', 'Split contrast', 'Révéler deux états par un balayage, sans inventer un avant/après.', 'Reveal two explicit states with a wipe; never invent a before/after relationship.', 2),
    'callout': ('Encadré ciblé', 'Callout', 'Isoler une notion avec un repère graphique ; sans pointage automatique dans une photo.', 'Highlight a concept with a graphic marker; no automatic pointing inside photographs.', 2),
    'quote': ('Citation', 'Quotation', 'Présenter une citation exacte, dite et sourcée.', 'Display an exact spoken and sourced quotation; use spotlight for a narrator statement.', 1),
    'list_reveal': ('Énumération rythmée', 'Rhythmic list', 'Révéler jusqu’à quatre points avec une emphase active.', 'Reveal up to four short points with active emphasis.', 4),
}
TEMPLATES = tuple(CATALOG)
CHAR_LIMITS = {'keywords': 32, 'orbit': 48, 'comparison': 64, 'split': 48, 'list_reveal': 48, 'callout': 64}


def catalog() -> list[dict]:
    return [{'key': key, 'label': v[0], 'label_en': v[1], 'description': v[2], 'description_en': v[3],
             'max_steps': v[4], 'max_chars': CHAR_LIMITS.get(key, 80)} for key, v in CATALOG.items()]


def guidance() -> str:
    return '\n'.join(f'- {t["key"]}: {t["description_en"]} Maximum {t["max_steps"]} labels, {t["max_chars"]} characters each.' for t in catalog())


def visual_schema() -> dict:
    return {'type': 'object', 'additionalProperties': False,
            'required': ['heading', 'steps', 'template', 'media', 'reason', 'options', 'metric', 'quote'],
            'properties': {
                'heading': {'type': 'string', 'maxLength': 48},
                'steps': {'type': 'array', 'maxItems': 4, 'items': {'type': 'string', 'maxLength': 80}},
                'template': {'type': 'string', 'enum': list(TEMPLATES)},
                'media': {'type': 'string', 'enum': ['image', 'motion', 'either']},
                'reason': {'type': 'string', 'maxLength': 240},
                'options': {'type': 'object', 'additionalProperties': False, 'required': list(motion_timing.DEFAULTS),
                    'properties': {'motion_style': {'type': 'string', 'enum': list(motion_timing.STYLES)},
                        'enter': {'type': 'string', 'enum': list(motion_timing.ENTERS)},
                        'emphasis': {'type': 'string', 'enum': list(motion_timing.EMPHASES)},
                        'ambient': {'type': 'boolean'}, 'surface': {'type': 'string', 'enum': list(motion_timing.SURFACES)}}},
                'metric': {'type': 'object', 'additionalProperties': False, 'required': ['value', 'label', 'qualifier'],
                    'properties': {'value': {'type': 'string', 'maxLength': 26}, 'label': {'type': 'string', 'maxLength': 64},
                                   'qualifier': {'type': 'string', 'maxLength': 48}}},
                'quote': {'type': 'object', 'additionalProperties': False, 'required': ['text', 'attribution'],
                    'properties': {'text': {'type': 'string', 'maxLength': 180}, 'attribution': {'type': 'string', 'maxLength': 80}}}}}


def suggest(text: str, count: int) -> str:
    lower = text.casefold()
    if count == 1 or text.rstrip().endswith('?'):
        return 'spotlight'
    if any(w in lower for w in ('contrairement', 'tandis que', 'whereas', 'versus')) and count == 2:
        return 'comparison'
    if any(w in lower for w in ('la nuit', 'le jour', 'ensuite', 'puis', 'then', 'in the night')):
        return 'timeline'
    if any(w in lower for w in ('moins', 'cause', 'évapor', 'because', 'therefore')):
        return 'flow'
    return 'keywords'


def prepare(template: str, heading: str, steps: list[str], seconds: float, data: dict | None = None,
            options: dict | None = None, cues: list[float | None] | None = None, profile: str | None = None) -> dict:
    """Bounded layout payload. Source and narration validation happens in voiceover_editorial."""
    seconds = motion_timing.duration(seconds)
    template = template if template in CATALOG else 'flow'
    data = data if isinstance(data, dict) else {}
    labels = [' '.join(s.split()) for s in steps if isinstance(s, str) and s.strip()] if isinstance(steps, (list, tuple)) else []
    fallback = ''
    if template == 'metric':
        metric = data.get('metric') or {}
        if isinstance(metric, dict) and isinstance(metric.get('value'), str) and re.search(r'\d', metric['value']) and metric.get('label'):
            labels = [str(metric['value']) + ' ' + str(metric['label'])]
        else:
            template, fallback = 'spotlight', 'Aucune valeur structurée validée.'
    if template == 'quote':
        quote = data.get('quote') or {}
        if isinstance(quote, dict) and isinstance(quote.get('text'), str) and 20 <= len(quote['text']) <= 180:
            labels = [quote['text']]
        else:
            template, fallback = 'spotlight', 'Aucune citation structurée validée.'
    if template not in ('metric', 'quote') and any(len(s) > CHAR_LIMITS.get(template, 80) for s in labels):
        template, fallback = 'flow', 'Libellé trop long pour ce modèle ; composition lisible conservée.'
    labels = [s for s in labels if len(s) <= (180 if template == 'quote' else 110 if template == 'metric' else 80)][:CATALOG[template][4]]
    if template in ('comparison', 'split') and len(labels) < 2:
        template, fallback = 'spotlight', 'Deux éléments sont nécessaires pour un contraste.'
    character = motion_presets.profile(profile)
    opts = motion_presets.allow(motion_timing.options(options), character)
    timing = motion_timing.schedule(seconds, len(labels), cues, opts['motion_style'], character['key'])
    return {'profile': character, 'template': template, 'heading': str(heading)[:48], 'labels': labels, 'data': data,
            'options': opts, 'timing': timing, 'fallback_reason': fallback}


def build(slide_id: str, heading: str, steps: list[str], seconds: float, template: str = 'flow',
          accent: str = '#9FDDE4', preview: bool = False, *, data: dict | None = None,
          options: dict | None = None, cues: list[float | None] | None = None,
          profile: str | None = None, design: str = short_design.CLASSIC) -> tuple[str, dict]:
    content = prepare(template, heading, steps, seconds, data, options, cues, profile)
    slide_id = slide_id if re.fullmatch(r'[\w-]{1,64}', slide_id) else 'motion'
    template = content['template']
    seconds = content['timing']['seconds']
    labels = content['labels']
    editorial = design == short_design.EDITORIAL
    color = short_design.GOLD if editorial else motion_theme.accent(accent)
    size = 62 if len(labels) <= 2 and max(map(len, labels), default=0) <= 64 else 48
    if template == 'keywords':
        size = 68
    markup, layout_css = motion_layouts.layout(template, content['heading'], labels, content['data'])
    cfg = {'id': slide_id, 'template': template, 'timing': content['timing'], 'options': content['options'],
           'profile': content['profile'], 'accent': color, 'preview': bool(preview), 'fallback_reason': content['fallback_reason']}
    config = json.dumps(cfg, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    runtime = Path(__file__).with_name('motion_runtime.js').read_text(encoding='utf-8')
    # HyperFrames collects script bodies as JavaScript, including application/json blocks.
    # Pass the escaped JSON as an IIFE argument so browser and export execute identical code.
    runtime = runtime.replace('__MOTION_CONFIG__', config)
    base_style = short_design.style_css(design) if preview else ''
    background = short_design.INK if editorial else '#0A1628'
    wrapper = f'body{{margin:0;background:{background};color:#fff}}#stage{{width:1080px;height:1920px;position:relative}}' if preview else ''
    stylesheet = '' if preview else '<link rel="stylesheet" href="../style.css">'
    design_css = motion_theme.EDITORIAL_CSS if editorial else ''
    css_class = ' editorial' if editorial else ''
    document = f'''<!doctype html><html><head><meta charset="utf-8">
{stylesheet}
<script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
<style>{base_style}{wrapper}{motion_theme.css(color, size)}{layout_css}{design_css}</style></head><body>
<div id="stage" class="short" data-composition-id="{html.escape(slide_id, quote=True)}" data-duration="{seconds}">
<div class="motion {template} surface-{content['options']['surface']}{css_class}"><div class="md-surface"></div>{markup}</div></div>
<script>{runtime}</script></body></html>'''
    return document, cfg


def render_html(slide_id: str, heading: str, steps: list[str], seconds: float, template: str = 'flow',
                accent: str = '#9FDDE4', preview: bool = False, **kwargs) -> str:
    return build(slide_id, heading, steps, seconds, template, accent, preview, **kwargs)[0]


def demo_payload(template: str, language: str = 'fr') -> dict:
    """Clearly illustrative catalogue content, separate from production source validation."""
    french = language == 'fr'
    samples = {
        'flow': ('Un mécanisme', ['Air très humide', 'Évaporation ralentie', 'Refroidissement moins efficace']),
        'steps': ('Comment procéder', ['Observer', 'Comparer', 'Vérifier']),
        'comparison': ('Deux situations', ['Air sec', 'Air humide']),
        'timeline': ('Au fil du temps', ['Le jour', 'En soirée', 'La nuit']),
        'keywords': ('Les idées importantes', ['Comprendre', 'Expliquer', 'Retenir']),
        'spotlight': ('Une question', ['Et dans votre quartier ?', 'Que constatez-vous ?']),
        'orbit': ('Un sujet, plusieurs facteurs', ['Le lieu', 'Les habitants', 'Les activités']),
        'metric': ('Exemple de donnée', []),
        'split': ('Deux états', ['Avant la transformation', 'Après la transformation']),
        'callout': ('Une notion à retenir', ['Le détail qui change tout']),
        'quote': ('Exemple de citation', []),
        'list_reveal': ('Une démarche claire', ['Observer', 'Comprendre', 'Vérifier', 'Expliquer']),
    }
    english = {
        'flow': ('A mechanism', ['Humid air', 'Slower evaporation', 'Less effective cooling']),
        'steps': ('How it works', ['Observe', 'Compare', 'Check']),
        'comparison': ('Two situations', ['Dry air', 'Humid air']),
        'timeline': ('Over time', ['Daytime', 'Evening', 'Night']),
        'keywords': ('Key ideas', ['Understand', 'Explain', 'Remember']),
        'spotlight': ('A question', ['What about your neighbourhood?', 'What do you notice?']),
        'orbit': ('One subject, several factors', ['The place', 'The people', 'The activities']),
        'metric': ('Example data', []),
        'split': ('Two states', ['Before the change', 'After the change']),
        'callout': ('A key concept', ['The detail that changes everything']),
        'quote': ('Example quotation', []),
        'list_reveal': ('A clear approach', ['Observe', 'Understand', 'Check', 'Explain']),
    }
    heading, labels = (samples if french else english)[template]
    data = {}
    if template == 'metric':
        data['metric'] = {'value': '1 200', 'label': 'participants', 'qualifier': 'Exemple' if french else 'Example'}
    elif template == 'quote':
        data['quote'] = {'text': "Une idée claire vaut mieux qu'une longue liste." if french else 'One clear idea is better than a long list.',
                         'attribution': 'Exemple fictif' if french else 'Fictional example'}
    return {'heading': heading, 'steps': labels, 'data': data,
            'options': {'motion_style': 'calm' if template in ('quote', 'metric') else 'balanced',
                        'enter': 'reveal' if template in ('split', 'keywords') else 'scale',
                        'emphasis': 'underline' if template in ('quote', 'metric') else 'accent',
                        'ambient': True, 'surface': 'glow' if template in ('quote', 'metric', 'spotlight') else 'grid'}}
