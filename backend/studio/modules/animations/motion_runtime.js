/* One seekable GSAP timeline for preview and export. No wall-clock or unseeded animation. */
((cfg) => {
  const build = () => {
    const root = document.querySelector('.motion');
    const nodes = [...root.querySelectorAll('.md-node')];
    const tl = gsap.timeline({ paused: true });
    const starts = cfg.timing.starts;
    const seconds = cfg.timing.seconds;
    const enter = cfg.timing.enter;
    const exit = cfg.timing.exit;
    const serial = cfg.template === 'spotlight';
    const p = cfg.profile;
    const until = i => (i + 1 < nodes.length ? starts[i + 1] : seconds - exit);
    gsap.set(root, { autoAlpha: 0 });
    gsap.set(nodes, { opacity: serial ? 0 : 0.22 });
    gsap.set('.md-underline', { scaleX: 0 });
    tl.fromTo(root, { autoAlpha: 0 }, { autoAlpha: 1, duration: enter, ease: p.soft }, 0);
    const heading = root.querySelector('h2, .md-hub');
    if (heading && p.distance) tl.fromTo(heading, { y: p.distance }, { y: 0, duration: enter, ease: p.ease }, 0);
    const svg = root.querySelector('.md-links');
    if (svg && nodes.length) {
      const origin = root.getBoundingClientRect();
      const center = el => {
        const r = el.getBoundingClientRect();
        return [r.left + r.width / 2 - origin.left, r.top + r.height / 2 - origin.top];
      };
      const hub = root.querySelector('.md-hub');
      nodes.forEach((node, i) => {
        if (!hub && !i) return;
        const a = center(hub || nodes[i - 1]), b = center(node);
        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', `M${a[0]},${a[1]} L${b[0]},${b[1]}`);
        svg.appendChild(path);
        const length = path.getTotalLength();
        gsap.set(path, { strokeDasharray: length, strokeDashoffset: length });
        tl.to(path, { strokeDashoffset: 0, duration: Math.min(p.draw, Math.max(until(i) - starts[i], 0.15)), ease: p.soft }, starts[i]);
      });
    }
    nodes.forEach((node, i) => {
      const at = starts[i];
      const next = until(i);
      const span = Math.min(enter, Math.max(next - at, 0.12));
      // Opacity and mask never overshoot; the transform carries the character of the profile.
      const reveal = cfg.options.enter === 'reveal' || (cfg.template === 'split' && p.enters.includes('reveal'));
      tl.fromTo(node, { opacity: 0 }, { opacity: 1, duration: span, immediateRender: false, ease: p.soft }, at);
      // The mask is wider than the element on the left, so a marker placed outside it (timeline) is not cut off.
      if (reveal) tl.fromTo(node, { clipPath: 'inset(-10% 100% -10% -80px)' }, { clipPath: 'inset(-10% 0% -10% -80px)', duration: span, immediateRender: false, ease: p.soft }, at);
      tl.fromTo(node, { y: cfg.options.enter === 'slide' ? p.distance : 0, scale: cfg.options.enter === 'scale' ? p.scale : 1 },
        { y: 0, scale: 1, duration: span, immediateRender: false, ease: p.ease }, at);
      // The parts of one element follow each other, inside the time left before the next element.
      // Without stagger only the value is handled: it is held back in every profile.
      [...node.querySelectorAll(p.stagger ? '.md-marker, .md-qualifier, .md-value, .md-attribution' : '.md-value')].forEach((part, k) => {
        const delay = Math.min(p.stagger * (k + 1), Math.max(next - at - span, 0));
        // A waiting element shows its marker and text; only the value is held back until its turn.
        const held = part.classList.contains('md-value');
        if (!held) tl.set(part, { opacity: 0, y: p.distance / 2 }, at);
        tl.fromTo(part, { opacity: 0 }, { opacity: 1, duration: span, immediateRender: held, ease: p.soft }, at + delay);
        tl.fromTo(part, { y: p.distance / 2 }, { y: 0, duration: span, immediateRender: held, ease: p.ease }, at + delay);
      });
      if (!serial) {
        tl.to(node, { borderColor: cfg.accent, duration: 0.15 }, at);
        if (i + 1 < nodes.length) tl.to(node, { opacity: p.settle, borderColor: '#ffffff26', duration: 0.2 }, next);
      } else {
        tl.to(node, { opacity: 0, duration: Math.min(.18, Math.max((next - at) * .2, .04)) }, Math.max(at, next - .18));
      }
      if (cfg.options.emphasis === 'underline') {
        const line = node.querySelector('.md-underline');
        if (line) tl.to(line, { scaleX: 1, duration: Math.min(.35, Math.max(next - at, .1)) }, at + .08);
      }
      if (cfg.options.emphasis === 'pulse' && next - at > enter + .34) {
        tl.to(node, { scale: 1.025, duration: .16, repeat: 1, yoyo: true, ease: 'sine.inOut' }, at + enter);
      }
    });
    if (cfg.options.ambient && seconds > 2) {
      tl.to('.md-surface', { y: -4, duration: (seconds - enter - exit) / 2, repeat: 1, yoyo: true, ease: 'sine.inOut' }, enter);
    }
    // Exit: the whole composition always fades, so it is gone at the end whatever the elements do.
    const leave = { rise: { y: -p.distance }, shrink: { scale: 0.9 }, wipe: { clipPath: 'inset(0% 0% 0% 100%)' } }[p.exit];
    if (leave) {
      const gap = Math.min(p.stagger, exit * 0.5 / Math.max(nodes.length, 1));
      const still = p.exit === 'wipe' ? { clipPath: 'inset(0% 0% 0% 0%)' } : {};
      nodes.forEach((node, i) => tl.fromTo(node, still, { ...leave, duration: Math.max(exit - gap * i, 0.05), immediateRender: false, ease: p.ease_out }, seconds - exit + gap * i));
    }
    tl.to(root, { autoAlpha: 0, duration: exit, ease: p.ease_out }, seconds - exit);
    tl.set({}, {}, seconds);
    window.__timelines = window.__timelines || {};
    window.__timelines[cfg.id] = tl;
    window.__motionConfig = cfg;
    if (cfg.preview) tl.repeat(-1).repeatDelay(.6).play(0);
  };
  if (document.fonts && document.fonts.status !== 'loaded') document.fonts.ready.then(build);
  else build();
})(/*motion-config*/__MOTION_CONFIG__);
