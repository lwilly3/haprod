"""Motion profiles: the character of the movement, one per kind of subject.

A profile is chosen once for a whole video, so every composition moves the same way. It only holds
bounded numbers and GSAP core eases; it never touches the content. The runtime reads the resolved
profile from the configuration and has no default of its own.

PROFILES holds the factory values. The author can tune some of them in the Settings (TUNABLE, and the camera
moves); only what differs from the factory is stored, in data/motion.json: {profile: {field: value}}.
"""
import json

from ...config import DATA_DIR

SETTINGS_FILE = DATA_DIR / 'motion.json'
# what the Settings let the author tune, per profile: (min, max, step)
TUNABLE = {'tempo': (.5, 2.0, .05), 'distance': (0, 80, 2), 'stagger': (0, .3, .01), 'exit_s': (.1, .8, .02),
           'travel': (0, .25, .01), 'dissolve': (0, 1.0, .05)}
MOVES = ('push', 'pan_right', 'pull', 'pan_left')

# ease: transforms on entry · soft: opacity and masks on entry · ease_out: exit
# tempo: multiplier of the entry duration set by motion_style · distance: travel in px
# scale: starting scale of a "scale" entry · stagger: delay between the parts of one element, and
# between elements on exit · exit: how elements leave · exit_s: exit duration · draw: link drawing
# duration · settle: opacity of an element once the next one is active
# enters, emphases, ambient: the movements the profile allows. A sequence chooses inside them; a choice
# outside falls back to the first one, so a profile keeps its character whatever the sequence asks.
# moves: the camera moves allowed on a still image, in the order an automatic choice goes through them ·
# travel: how far the camera goes (share of the image) · dissolve: crossfade between two shots, 0 for a cut
PROFILES = {
    'editorial': {'label': 'Éditorial', 'label_en': 'Editorial',
                  'description': 'Net et posé : glissement court, sortie en fondu. Actualité, société, politique.',
                  'description_en': 'Crisp and composed: short slide, fade out. News, society, politics.',
                  'enters': ('slide', 'fade', 'reveal'), 'emphases': ('accent', 'pulse', 'underline'), 'ambient': True,
                  'moves': ('push', 'pan_right', 'pull', 'pan_left'), 'travel': .12, 'dissolve': .3,
                  'ease': 'power3.out', 'soft': 'power2.out', 'ease_out': 'power2.in', 'tempo': 1.0,
                  'distance': 28, 'scale': .94, 'stagger': .08, 'exit': 'fade', 'exit_s': .28, 'draw': .5, 'settle': .58},
    'pedagogy': {'label': 'Pédagogie', 'label_en': 'Explainer',
                 'description': 'Progressif : tracés qui se dessinent, étapes passées qui restent lisibles. Éducation, santé, sujets à expliquer.',
                 'description_en': 'Progressive: links draw themselves, past steps stay readable. Education, health, subjects to explain.',
                 'enters': ('slide', 'fade', 'reveal'), 'emphases': ('accent', 'pulse', 'underline'), 'ambient': True,
                 'moves': ('push', 'pull'), 'travel': .10, 'dissolve': .5,
                 'ease': 'power2.inOut', 'soft': 'power1.out', 'ease_out': 'power1.in', 'tempo': 1.25,
                 'distance': 20, 'scale': .96, 'stagger': .15, 'exit': 'fade', 'exit_s': .32, 'draw': .8, 'settle': .72},
    'social': {'label': 'Social dynamique', 'label_en': 'Social',
               'description': 'Vif : entrée en échelle avec dépassement, sortie rapide. Sport, culture, formats courts.',
               'description_en': 'Punchy: scale with overshoot, quick exit. Sport, culture, short formats.',
               'enters': ('scale', 'reveal'), 'emphases': ('accent', 'pulse', 'underline'), 'ambient': True,
               'moves': ('push', 'pan_right', 'pull', 'pan_left'), 'travel': .18, 'dissolve': 0.0,
               'ease': 'back.out(2)', 'soft': 'power2.out', 'ease_out': 'power3.in', 'tempo': .8,
               'distance': 46, 'scale': .82, 'stagger': .05, 'exit': 'shrink', 'exit_s': .2, 'draw': .3, 'settle': .45},
    'corporate': {'label': 'Institutionnel', 'label_en': 'Corporate',
                  'description': 'Minimal : fondu seul, lent, sans déplacement, ni masque, ni pulsation. Communication institutionnelle.',
                  'description_en': 'Minimal: fade only, slow, no travel, mask or pulse. Institutional communication.',
                  'enters': ('fade',), 'emphases': ('accent', 'underline'), 'ambient': False,
                  'moves': ('push',), 'travel': .06, 'dissolve': .6,
                  'ease': 'sine.out', 'soft': 'sine.out', 'ease_out': 'sine.in', 'tempo': 1.5,
                  'distance': 0, 'scale': 1.0, 'stagger': 0.0, 'exit': 'fade', 'exit_s': .45, 'draw': .9, 'settle': .72},
}
DEFAULT = 'editorial'
EXITS = ('fade', 'rise', 'shrink', 'wipe')
_TEXT = ('label', 'label_en', 'description', 'description_en')
# economy stays editorial: most of it is news, and a section is only a starting point for the author
_BY_TOPIC = {'sport': 'social', 'culture': 'social', 'education': 'pedagogy', 'sante': 'pedagogy'}


def _clean(values) -> dict:
    """The tuned values that are usable: numbers inside their bounds, at least one known camera move."""
    out = {}
    for field, (low, high, _) in TUNABLE.items():
        value = values.get(field) if isinstance(values, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high:
            out[field] = value
    moves = values.get('moves') if isinstance(values, dict) else None
    if isinstance(moves, list) and any(m in moves for m in MOVES):
        out['moves'] = tuple(m for m in MOVES if m in moves)
    return out


def _tuned() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return {key: _clean(values) for key, values in data.items() if key in PROFILES} if isinstance(data, dict) else {}


def _effective(key: str) -> dict:
    return {**PROFILES[key], **_tuned().get(key, {})}


def profile(key: str | None) -> dict:
    """The resolved numbers the runtime needs, with the author's tuning; an unknown key falls back to the
    default profile."""
    key = key if key in PROFILES else DEFAULT
    return {'key': key, **{k: list(v) if isinstance(v, tuple) else v for k, v in _effective(key).items() if k not in _TEXT}}


def settings() -> dict:
    """What the Settings show: each profile with its current and factory values, and the bounds."""
    tuned = _tuned()
    pick = lambda values: {**{f: values[f] for f in TUNABLE}, 'moves': list(values['moves'])}  # noqa: E731
    return {'fields': [{'key': f, 'min': low, 'max': high, 'step': step} for f, (low, high, step) in TUNABLE.items()],
            'moves': list(MOVES),
            'profiles': [{'key': key, **{k: value[k] for k in _TEXT}, 'values': pick({**value, **tuned.get(key, {})}),
                          'defaults': pick(value), 'tuned': bool(tuned.get(key))} for key, value in PROFILES.items()]}


def save(key: str, values: dict) -> dict:
    """Replaces the tuning of one profile; an empty `values` brings it back to the factory values."""
    if key not in PROFILES:
        raise ValueError('profil de mouvement inconnu')
    if not isinstance(values, dict) or set(values) - set(TUNABLE) - {'moves'}:
        raise ValueError('réglage de mouvement inconnu')
    kept = _clean(values)
    if set(kept) != set(values):
        raise ValueError('valeur hors limites, ou aucun mouvement de caméra')
    factory = {**PROFILES[key], 'moves': tuple(m for m in MOVES if m in PROFILES[key]['moves'])}
    # the author's order of camera moves is the factory one when the set is the same
    kept = {f: v for f, v in kept.items() if (set(v) != set(factory[f]) if f == 'moves' else v != factory[f])}
    data = {k: {f: list(v) if isinstance(v, tuple) else v for f, v in found.items()} for k, found in _tuned().items() if k != key and found}
    if kept:
        data[key] = {f: list(v) if isinstance(v, tuple) else v for f, v in kept.items()}
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = SETTINGS_FILE.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(SETTINGS_FILE)
    return settings()


def allow(options: dict, character: dict) -> dict:
    """The options of a sequence, kept inside what the profile allows."""
    return {**options,
            'enter': options['enter'] if options['enter'] in character['enters'] else character['enters'][0],
            'emphasis': options['emphasis'] if options['emphasis'] in character['emphases'] else character['emphases'][0],
            'ambient': options['ambient'] and character['ambient']}


def move(asked: str | None, index: int, character: dict) -> str:
    """The camera move of the image shot number `index`: the author's when the profile allows it, otherwise
    the profile's moves one after the other, so two shots in a row do not move the same way."""
    return asked if asked in character['moves'] else character['moves'][index % len(character['moves'])]


def recommend(category: str | None) -> str:
    """Conservative choice from the newsroom section when the author has not chosen."""
    return _BY_TOPIC.get(category or '', DEFAULT)


def catalog() -> list[dict]:
    """What the interface shows: the texts, and the movements each profile allows."""
    return [{'key': key, **{k: value[k] for k in _TEXT}, 'enters': list(value['enters']),
             'emphases': list(value['emphases']), 'ambient': value['ambient'], 'moves': list(_effective(key)['moves'])}
            for key, value in PROFILES.items()]
