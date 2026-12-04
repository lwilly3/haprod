"""Motion profiles: the character of the movement, one per kind of subject.

A profile is chosen once for a whole video, so every composition moves the same way. It only holds
bounded numbers and GSAP core eases; it never touches the content. The runtime reads the resolved
profile from the configuration and has no default of its own.
"""

# ease: transforms on entry · soft: opacity and masks on entry · ease_out: exit
# tempo: multiplier of the entry duration set by motion_style · distance: travel in px
# scale: starting scale of a "scale" entry · stagger: delay between the parts of one element, and
# between elements on exit · exit: how elements leave · exit_s: exit duration · draw: link drawing
# duration · settle: opacity of an element once the next one is active
# enters, emphases, ambient: the movements the profile allows. A sequence chooses inside them; a choice
# outside falls back to the first one, so a profile keeps its character whatever the sequence asks.
PROFILES = {
    'editorial': {'label': 'Éditorial', 'label_en': 'Editorial',
                  'description': 'Net et posé : glissement court, sortie en fondu. Actualité, société, politique.',
                  'description_en': 'Crisp and composed: short slide, fade out. News, society, politics.',
                  'enters': ('slide', 'fade', 'reveal'), 'emphases': ('accent', 'pulse', 'underline'), 'ambient': True,
                  'ease': 'power3.out', 'soft': 'power2.out', 'ease_out': 'power2.in', 'tempo': 1.0,
                  'distance': 28, 'scale': .94, 'stagger': .08, 'exit': 'fade', 'exit_s': .28, 'draw': .5, 'settle': .58},
    'pedagogy': {'label': 'Pédagogie', 'label_en': 'Explainer',
                 'description': 'Progressif : tracés qui se dessinent, étapes passées qui restent lisibles. Éducation, santé, sujets à expliquer.',
                 'description_en': 'Progressive: links draw themselves, past steps stay readable. Education, health, subjects to explain.',
                 'enters': ('slide', 'fade', 'reveal'), 'emphases': ('accent', 'pulse', 'underline'), 'ambient': True,
                 'ease': 'power2.inOut', 'soft': 'power1.out', 'ease_out': 'power1.in', 'tempo': 1.25,
                 'distance': 20, 'scale': .96, 'stagger': .15, 'exit': 'fade', 'exit_s': .32, 'draw': .8, 'settle': .72},
    'social': {'label': 'Social dynamique', 'label_en': 'Social',
               'description': 'Vif : entrée en échelle avec dépassement, sortie rapide. Sport, culture, formats courts.',
               'description_en': 'Punchy: scale with overshoot, quick exit. Sport, culture, short formats.',
               'enters': ('scale', 'reveal'), 'emphases': ('accent', 'pulse', 'underline'), 'ambient': True,
               'ease': 'back.out(2)', 'soft': 'power2.out', 'ease_out': 'power3.in', 'tempo': .8,
               'distance': 46, 'scale': .82, 'stagger': .05, 'exit': 'shrink', 'exit_s': .2, 'draw': .3, 'settle': .45},
    'corporate': {'label': 'Institutionnel', 'label_en': 'Corporate',
                  'description': 'Minimal : fondu seul, lent, sans déplacement, ni masque, ni pulsation. Communication institutionnelle.',
                  'description_en': 'Minimal: fade only, slow, no travel, mask or pulse. Institutional communication.',
                  'enters': ('fade',), 'emphases': ('accent', 'underline'), 'ambient': False,
                  'ease': 'sine.out', 'soft': 'sine.out', 'ease_out': 'sine.in', 'tempo': 1.5,
                  'distance': 0, 'scale': 1.0, 'stagger': 0.0, 'exit': 'fade', 'exit_s': .45, 'draw': .9, 'settle': .72},
}
DEFAULT = 'editorial'
EXITS = ('fade', 'rise', 'shrink', 'wipe')
_TEXT = ('label', 'label_en', 'description', 'description_en')
# economy stays editorial: most of it is news, and a section is only a starting point for the author
_BY_TOPIC = {'sport': 'social', 'culture': 'social', 'education': 'pedagogy', 'sante': 'pedagogy'}


def profile(key: str | None) -> dict:
    """The resolved numbers the runtime needs; an unknown key falls back to the default profile."""
    key = key if key in PROFILES else DEFAULT
    return {'key': key, **{k: list(v) if isinstance(v, tuple) else v for k, v in PROFILES[key].items() if k not in _TEXT}}


def allow(options: dict, character: dict) -> dict:
    """The options of a sequence, kept inside what the profile allows."""
    return {**options,
            'enter': options['enter'] if options['enter'] in character['enters'] else character['enters'][0],
            'emphasis': options['emphasis'] if options['emphasis'] in character['emphases'] else character['emphases'][0],
            'ambient': options['ambient'] and character['ambient']}


def recommend(category: str | None) -> str:
    """Conservative choice from the newsroom section when the author has not chosen."""
    return _BY_TOPIC.get(category or '', DEFAULT)


def catalog() -> list[dict]:
    """What the interface shows: the texts, and the movements each profile allows."""
    return [{'key': key, **{k: value[k] for k in _TEXT}, 'enters': list(value['enters']),
             'emphases': list(value['emphases']), 'ambient': value['ambient']} for key, value in PROFILES.items()]
