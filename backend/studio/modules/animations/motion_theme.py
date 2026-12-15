"""Shared typography, protected area and validated palette, independent of choreography."""
from . import short_design


def accent(value: str) -> str:
    if isinstance(value, str) and len(value) == 7 and value[0] == '#' and all(c in '0123456789abcdefABCDEF' for c in value[1:]):
        return value
    return '#9FDDE4'


def css(color: str, size: int = 52) -> str:
    return f"""
.motion {{ --ma:{accent(color)}; --md-size:{size}px; position:absolute; left:90px; right:90px; top:240px;
 color:#fff;font-family:"Space Grotesk","Inter",system-ui,sans-serif;isolation:isolate; }}
.motion * {{ box-sizing:border-box; }}
.motion h2 {{ font-size:68px;line-height:1.12;margin:0 0 38px;overflow-wrap:anywhere; }}
.md-surface {{ position:absolute;inset:-28px;z-index:-2;border-radius:36px;pointer-events:none; }}
.surface-glow .md-surface {{ background:radial-gradient(ellipse at 45% 35%,color-mix(in srgb,var(--ma) 16%,transparent),transparent 70%); }}
.surface-grid .md-surface {{ background-image:linear-gradient(#ffffff09 1px,transparent 1px),linear-gradient(90deg,#ffffff09 1px,transparent 1px);background-size:60px 60px; }}
.md-nodes {{ position:relative;display:flex;flex-direction:column;gap:28px; }}
.md-node {{ position:relative;display:flex;align-items:center;gap:22px;padding:26px 30px;min-height:104px;
 border:2px solid #ffffff26;border-radius:24px;background:#101c2ef0;font-size:var(--md-size);line-height:1.2;
 white-space:normal;overflow-wrap:anywhere; }}
.md-label {{ position:relative;min-width:0;max-width:100%;white-space:normal;overflow-wrap:anywhere; }}
.md-marker {{ width:14px;height:14px;flex:0 0 auto;border-radius:50%;background:var(--ma); }}
.md-underline {{ position:absolute;height:4px;left:0;right:0;bottom:-9px;background:var(--ma);transform-origin:left center; }}
.md-links {{ position:absolute;inset:0;width:100%;height:100%;overflow:visible;z-index:-1;pointer-events:none; }}
.md-links path {{ fill:none;stroke:var(--ma);stroke-width:3;opacity:.7; }}
"""


EDITORIAL_CSS = f"""
.motion.editorial {{ right:165px; color:{short_design.INK}; font-family:"Inter",system-ui,sans-serif; }}
.motion.editorial h2 {{ display:table; padding:14px 22px 16px; border-top:7px solid {short_design.TERRACOTTA};
  background:{short_design.PAPER}; font:700 58px/1.12 var(--font); margin-bottom:32px; }}
.motion.editorial .md-node, .motion.editorial .md-hub {{
  border:0; border-left:7px solid {short_design.TERRACOTTA}; border-radius:0; background:{short_design.PAPER}; }}
.motion.editorial .md-marker {{ background:{short_design.TERRACOTTA}; color:{short_design.PAPER}; border-radius:0; }}
.motion.editorial .md-underline {{ background:{short_design.TERRACOTTA}; }}
.motion.editorial .md-quote-mark, .motion.editorial .md-value {{ color:{short_design.TERRACOTTA}; }}
.motion.editorial .md-value, .motion.editorial blockquote, .motion.editorial .md-hub {{ font-family:var(--font); }}
.motion.editorial .md-qualifier, .motion.editorial .md-attribution {{ color:{short_design.INK}; font-family:var(--mono); }}
.motion.editorial.split .md-node:nth-child(2) {{ background:#EBDFC8; }}
.motion.editorial.quote .md-node {{ padding:32px 40px; }}
.motion.editorial.spotlight .md-nodes {{ height:530px; }}
"""
