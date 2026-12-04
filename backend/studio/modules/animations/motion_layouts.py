"""Template structures only. Text is escaped here; timing is supplied by the shared runtime."""
import html


def _escape(text) -> str:
    return html.escape(str(text))


def _node(label: str, index: int, marker: str = '') -> str:
    return (f'<div class="md-node" id="node-{index}"><span class="md-marker">{marker}</span>'
            f'<span class="md-label">{_escape(label)}<span class="md-underline"></span></span></div>')


def layout(template: str, heading: str, labels: list[str], data: dict) -> tuple[str, str]:
    title = f'<h2>{_escape(heading)}</h2>' if heading else ''
    nodes = ''.join(_node(s, i, str(i + 1) if template in ('steps', 'list_reveal') else '') for i, s in enumerate(labels))
    links = '<svg class="md-links" aria-hidden="true"></svg>' if template in ('flow', 'timeline', 'orbit') else ''
    if template == 'orbit':
        hub = f'<div class="md-hub">{_escape(heading)}</div>'
        return hub + f'<div class="md-nodes">{nodes}</div>' + links, _ORBIT
    if template == 'metric':
        metric = data.get('metric') or {}
        node = ('<div class="md-node" id="node-0"><div class="md-metric">'
                f'<div class="md-qualifier">{_escape(metric.get("qualifier", ""))}</div>'
                f'<div class="md-value">{_escape(metric.get("value", ""))}</div>'
                f'<div class="md-label">{_escape(metric.get("label", ""))}<span class="md-underline"></span></div>'
                '</div></div>')
        return title + '<div class="md-nodes">' + node + '</div>', _METRIC
    if template == 'quote':
        quote = data.get('quote') or {}
        size = 56 if len(quote.get('text', '')) > 130 else 66
        node = (f'<div class="md-node" id="node-0"><blockquote class="md-label">'
                f'<span class="md-quote-mark">“</span>{_escape(quote.get("text", ""))}'
                f'<span class="md-underline"></span></blockquote>'
                f'<div class="md-attribution">{_escape(quote.get("attribution", ""))}</div></div>')
        return title + '<div class="md-nodes">' + node + '</div>', _QUOTE + f'.quote blockquote{{font-size:{size}px;}}'
    extra = _CSS.get(template, '')
    if template == 'callout':
        title += '<div class="md-target" aria-hidden="true"><span></span></div>'
    return title + f'<div class="md-nodes">{nodes}</div>' + links, extra


_CSS = {
    'steps': '.steps .md-marker{width:60px;height:60px;display:grid;place-items:center;border-radius:16px;font-size:32px;font-weight:700;color:#0A1628;}',
    'comparison': '.comparison .md-nodes{display:grid;grid-template-columns:1fr 1fr;gap:22px;}.comparison .md-node{min-height:410px;flex-direction:column;align-items:flex-start;font-size:50px;padding:34px 26px;}.comparison .md-marker{width:80px;height:6px;border-radius:0;}',
    'timeline': '.timeline .md-nodes{margin-left:20px;padding-left:40px;}.timeline .md-marker{position:absolute;left:-51px;width:18px;height:18px;}',
    'keywords': '.keywords .md-node{border:0;border-left:6px solid var(--ma);border-radius:0;background:transparent;font-weight:700;min-height:130px;}.keywords .md-marker{display:none;}',
    'spotlight': '.spotlight .md-nodes{height:650px;}.spotlight .md-node{position:absolute;inset:0;justify-content:center;align-items:center;text-align:center;background:transparent;border:0;font-size:72px;font-weight:700;}.spotlight .md-marker{display:none;}',
    'split': '.split .md-nodes{gap:24px;}.split .md-node{min-height:260px;border-radius:6px;border-left:8px solid var(--ma);padding:36px;font-size:60px;}.split .md-node:nth-child(2){background:#244053;}.split .md-marker{display:none;}',
    'callout': '.callout .md-target{height:230px;display:grid;place-items:center;}.callout .md-target span{width:120px;height:120px;border:3px solid var(--ma);border-radius:50%;outline:1px solid #ffffff28;outline-offset:22px;}.callout .md-nodes:before{content:"";position:absolute;height:44px;border-left:3px solid var(--ma);top:-44px;left:50%;}.callout .md-node{border-color:var(--ma);font-size:62px;}.callout .md-marker{display:none;}',
    'list_reveal': '.list_reveal .md-nodes{gap:22px;}.list_reveal .md-node{font-size:46px;padding:22px 26px;min-height:100px;}.list_reveal .md-marker{width:42px;height:42px;display:grid;place-items:center;font-size:24px;color:#0A1628;}',
}

_ORBIT = '''
.orbit{height:940px;}
.orbit .md-hub{position:absolute;left:22%;top:0;width:56%;min-height:140px;border:2px solid var(--ma);border-radius:48px;padding:24px;text-align:center;font-size:54px;line-height:1.12;background:#101c2e;}
.orbit .md-nodes{position:absolute;inset:0;}
.orbit .md-node{position:absolute;width:43%;min-height:170px;border-radius:40px;text-align:center;justify-content:center;font-size:44px;padding:24px;}
.orbit .md-node:nth-child(1){left:0;top:340px;}
.orbit .md-node:nth-child(2){right:0;top:340px;}
.orbit .md-node:nth-child(3){left:28%;top:650px;}
.orbit .md-marker{display:none;}
'''
_METRIC = '''
.metric .md-node{min-height:480px;justify-content:center;text-align:center;border:0;background:transparent;}
.metric .md-value{font-size:142px;font-weight:700;line-height:1.05;color:var(--ma);letter-spacing:-.03em;margin:28px 0;}
.metric .md-qualifier{font-size:38px;color:#d0d9e4;}
.metric .md-label{font-size:52px;}
'''
_QUOTE = '''
.quote .md-node{display:block;min-height:450px;background:transparent;border:0;border-left:6px solid var(--ma);padding:18px 32px;}
.quote blockquote{margin:0;line-height:1.16;position:relative;}
.quote .md-quote-mark{display:block;font-size:150px;line-height:.7;color:var(--ma);margin-bottom:24px;}
.quote .md-attribution{font-size:34px;color:#d0d9e4;margin-top:44px;}
'''
