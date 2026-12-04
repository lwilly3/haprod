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
    gsap.set(root, { autoAlpha: 0 });
    gsap.set(nodes, { opacity: serial ? 0 : 0.22 });
    gsap.set('.md-underline', { scaleX: 0 });
    tl.fromTo(root, { y: 20 }, { y: 0, autoAlpha: 1, duration: enter }, 0);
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
        tl.to(path, { strokeDashoffset: 0, duration: Math.min(0.5, enter + 0.1), ease: 'power1.out' }, starts[i]);
      });
    }
    nodes.forEach((node, i) => {
      const at = starts[i];
      const next = i + 1 < nodes.length ? starts[i + 1] : seconds - exit;
      let from = { opacity: 0, y: 0, x: 0, scale: 1, clipPath: 'inset(0% 0% 0% 0%)' };
      if (cfg.options.enter === 'slide') from.y = 28;
      if (cfg.options.enter === 'scale') from.scale = 0.94;
      if (cfg.options.enter === 'reveal' || cfg.template === 'split') from.clipPath = 'inset(0% 100% 0% 0%)';
      tl.fromTo(node, from, { opacity: 1, y: 0, x: 0, scale: 1, clipPath: 'inset(0% 0% 0% 0%)',
        duration: Math.min(enter, Math.max(next - at, 0.12)), immediateRender: false, ease: 'power2.out' }, at);
      if (!serial) {
        tl.to(node, { borderColor: cfg.accent, duration: 0.15 }, at);
        if (i + 1 < nodes.length) tl.to(node, { opacity: 0.58, borderColor: '#ffffff26', duration: 0.2 }, next);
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
    tl.to(root, { autoAlpha: 0, duration: exit }, seconds - exit);
    tl.set({}, {}, seconds);
    window.__timelines = window.__timelines || {};
    window.__timelines[cfg.id] = tl;
    window.__motionConfig = cfg;
    if (cfg.preview) tl.repeat(-1).repeatDelay(.6).play(0);
  };
  if (document.fonts && document.fonts.status !== 'loaded') document.fonts.ready.then(build);
  else build();
})(/*motion-config*/__MOTION_CONFIG__);
