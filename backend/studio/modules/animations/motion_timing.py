"""Bounded, deterministic timing for preview and export; speech cues take precedence."""
import math
import re
import unicodedata

from . import motion_presets

STYLES = ('calm', 'balanced', 'snappy')
ENTERS = ('fade', 'slide', 'reveal', 'scale')
EMPHASES = ('accent', 'pulse', 'underline')
SURFACES = ('plain', 'glow', 'grid')
DEFAULTS = {'motion_style': 'balanced', 'enter': 'slide', 'emphasis': 'accent', 'ambient': False, 'surface': 'plain'}


def options(values: dict | None) -> dict:
    values = values if isinstance(values, dict) else {}
    return {'motion_style': values.get('motion_style') if values.get('motion_style') in STYLES else 'balanced',
            'enter': values.get('enter') if values.get('enter') in ENTERS else 'slide',
            'emphasis': values.get('emphasis') if values.get('emphasis') in EMPHASES else 'accent',
            'ambient': values.get('ambient') is True,
            'surface': values.get('surface') if values.get('surface') in SURFACES else 'plain'}


def duration(value) -> float:
    try:
        value = float(value)
    except (ValueError, TypeError):
        return 5.0
    return round(value, 3) if math.isfinite(value) and 1 <= value <= 60 else 5.0


def schedule(seconds: float, count: int, cues: list[float | None] | None = None, style: str = 'balanced',
             profile: str | None = None) -> dict:
    """motion_style sets the rhythm; the profile scales it and owns the exit duration."""
    character = motion_presets.profile(profile)
    seconds = duration(seconds)
    count = min(max(int(count), 0), 4)
    enter = min({'calm': .5, 'balanced': .35, 'snappy': .22}.get(style, .35) * character['tempo'], seconds * .15)
    leave = min(character['exit_s'], seconds * .12)
    first = enter + .05
    last = max(first, seconds - leave - .45)
    starts, matched = [], 0
    for i in range(count):
        distributed = first + (last - first) * i / max(count, 1)
        value = cues[i] if cues and i < len(cues) else None
        if isinstance(value, (int, float)) and math.isfinite(value):
            matched += 1
            at = max(first, min(float(value), last))
        else:
            at = distributed
        if starts:
            at = max(at, starts[-1] + min(.15, (last - first) / max(count, 1)))
        starts.append(round(min(at, last), 3))
    return {'seconds': seconds, 'enter': round(enter, 3), 'exit': round(leave, 3), 'starts': starts,
            'source': 'voice' if count and matched == count else 'mixed' if matched else 'distributed'}


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize('NFKD', text.casefold())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.findall(r'[^\W_]+', text)


_LIGHT = set('le la les l un une des de d du au aux a et est ce ces cette il elle ils elles se s en the a an of to is are'.split())


def align_labels(labels: list[str], words: list[dict], start: float, end: float) -> list[float | None]:
    """Find ordered content words inside the sequence; unmatched labels retain an explicit fallback."""
    heard = [(token, float(w['start'])) for w in words if start - .15 <= float(w['start']) < end
             for token in _tokens(str(w['text'])) if token not in _LIGHT]
    result, cursor = [], 0
    for label in labels:
        wanted = [t for t in _tokens(label) if t not in _LIGHT]
        match = None
        if wanted:
            for first in range(cursor, len(heard)):
                if heard[first][0] != wanted[0]:
                    continue
                pos = first + 1
                for token in wanted[1:]:
                    found = next((j for j in range(pos, min(pos + 7, len(heard))) if heard[j][0] == token), None)
                    if found is None:
                        break
                    pos = found + 1
                else:
                    match = max(0.0, heard[first][1] - start)
                    cursor = first + 1
                    break
        result.append(match)
    return result
