/* ==========================================================================
   Smart Garage — Holographic Industrial HUD FX Engine (hud-fx.js)
   Спільний легкий модуль живих голографічних ефектів для / та /dashboard:
   - Canvas-шар ціанових мікро-частинок і нижніх бурштиново-золотих іскор
   - Інтерактивне підсвічування під курсором (--mx, --my)
   - Енергетичний імпульс-хвиля (ripple) при натисканні
   - Повна повага до prefers-reduced-motion та пауза при document.hidden
   ========================================================================== */

(function initSmartGarageHudFx() {
    'use strict';

    const reducedMotionQuery = window.matchMedia
        ? window.matchMedia('(prefers-reduced-motion: reduce)')
        : { matches: false };

    let prefersReducedMotion = Boolean(reducedMotionQuery.matches);

    if (typeof reducedMotionQuery.addEventListener === 'function') {
        reducedMotionQuery.addEventListener('change', (evt) => {
            prefersReducedMotion = Boolean(evt.matches);
            if (prefersReducedMotion) {
                stopParticlesLoop();
            } else {
                startParticlesLoop();
            }
        });
    }

    // ----------------------------------------------------------------------
    // 1. CANVAS PARTICLES: Holographic Cyan Motes + Bottom Molten Amber Sparks
    // ----------------------------------------------------------------------
    const CYAN_PALETTE = [
        'rgba(0, 229, 255, ',
        'rgba(56, 246, 255, ',
        'rgba(125, 249, 255, ',
        'rgba(0, 184, 212, '
    ];
    const AMBER_PALETTE = [
        'rgba(255, 179, 0, ',
        'rgba(255, 213, 79, ',
        'rgba(255, 145, 0, ',
        'rgba(255, 111, 0, '
    ];

    let canvas = null;
    let ctx = null;
    let width = 0;
    let height = 0;
    let dpr = 1;
    let particles = [];
    let rafId = null;
    let lastTs = 0;

    function createParticle(kind, initialSpawn) {
        const isAmber = kind === 'amber';
        const w = Math.max(width, 320);
        const h = Math.max(height, 320);

        if (isAmber) {
            return {
                kind: 'amber',
                x: Math.random() * w,
                y: initialSpawn ? h * (0.76 + Math.random() * 0.24) : h + Math.random() * 24,
                vx: (Math.random() - 0.5) * 14,
                vy: -(14 + Math.random() * 24),
                size: 1.1 + Math.random() * 2.1,
                alpha: 0.28 + Math.random() * 0.58,
                phase: Math.random() * Math.PI * 2,
                twinkleSpeed: 1.6 + Math.random() * 2.2,
                color: AMBER_PALETTE[Math.floor(Math.random() * AMBER_PALETTE.length)]
            };
        }

        return {
            kind: 'cyan',
            x: Math.random() * w,
            y: initialSpawn ? Math.random() * (h * 0.85) : h * 0.84 + Math.random() * 30,
            vx: (Math.random() - 0.5) * 10,
            vy: -(6 + Math.random() * 14),
            size: 0.9 + Math.random() * 1.9,
            alpha: 0.2 + Math.random() * 0.48,
            phase: Math.random() * Math.PI * 2,
            twinkleSpeed: 1.1 + Math.random() * 1.8,
            color: CYAN_PALETTE[Math.floor(Math.random() * CYAN_PALETTE.length)]
        };
    }

    function seedParticles() {
        const isCompact = width < 768;
        const cyanCount = isCompact ? 16 : 24;
        const amberCount = isCompact ? 11 : 16;
        particles = [];
        for (let i = 0; i < cyanCount; i += 1) {
            particles.push(createParticle('cyan', true));
        }
        for (let i = 0; i < amberCount; i += 1) {
            particles.push(createParticle('amber', true));
        }
    }

    function resizeCanvas() {
        if (!canvas || !ctx) return;
        dpr = Math.min(window.devicePixelRatio || 1, 1.5);
        width = window.innerWidth || document.documentElement.clientWidth || 1280;
        height = window.innerHeight || document.documentElement.clientHeight || 720;
        canvas.width = Math.floor(width * dpr);
        canvas.height = Math.floor(height * dpr);
        canvas.style.width = `${width}px`;
        canvas.style.height = `${height}px`;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

        if (particles.length === 0) {
            seedParticles();
        }
        if (prefersReducedMotion) {
            drawParticlesFrame(0, false);
        }
    }

    function drawParticlesFrame(dt, animate) {
        if (!ctx) return;
        ctx.clearRect(0, 0, width, height);

        const timeSec = performance.now() * 0.001;
        for (let i = 0; i < particles.length; i += 1) {
            const p = particles[i];

            if (animate) {
                const sway = Math.sin(timeSec * p.twinkleSpeed + p.phase) * (p.kind === 'amber' ? 8 : 5);
                p.x += (p.vx + sway) * dt;
                p.y += p.vy * dt;

                if (p.kind === 'amber') {
                    // Загасання та переродження іскор уздовж нижньої енергошини
                    if (p.y < height * 0.66 || p.x < -20 || p.x > width + 20) {
                        particles[i] = createParticle('amber', false);
                        continue;
                    }
                } else {
                    if (p.y < -16 || p.x < -20 || p.x > width + 20) {
                        particles[i] = createParticle('cyan', false);
                        continue;
                    }
                }
            }

            let fade = 1;
            if (p.kind === 'amber') {
                const railTop = height * 0.66;
                const span = Math.max(height - railTop, 1);
                const progress = (p.y - railTop) / span; // 1 біля низу -> 0 у верхній межі шини
                fade = Math.max(0, Math.min(1, progress * 1.45));
            } else if (p.y < 80) {
                fade = Math.max(0, p.y / 80);
            }

            const twinkle = 0.68 + 0.32 * Math.sin(timeSec * p.twinkleSpeed + p.phase);
            const finalAlpha = Math.max(0.03, Math.min(0.95, p.alpha * twinkle * fade));

            // М'яке голографічне гало
            const glowRadius = p.size * (p.kind === 'amber' ? 4.4 : 3.8);
            const grad = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, glowRadius);
            grad.addColorStop(0, `${p.color}${(finalAlpha * 0.95).toFixed(3)})`);
            grad.addColorStop(0.38, `${p.color}${(finalAlpha * 0.35).toFixed(3)})`);
            grad.addColorStop(1, `${p.color}0)`);

            ctx.fillStyle = grad;
            ctx.beginPath();
            ctx.arc(p.x, p.y, glowRadius, 0, Math.PI * 2);
            ctx.fill();

            // Яскраве ядро частинки
            ctx.fillStyle = p.kind === 'amber'
                ? `rgba(255, 244, 200, ${Math.min(1, finalAlpha * 1.15).toFixed(3)})`
                : `rgba(236, 254, 255, ${Math.min(1, finalAlpha * 1.1).toFixed(3)})`;
            ctx.beginPath();
            ctx.arc(p.x, p.y, p.size * 0.58, 0, Math.PI * 2);
            ctx.fill();
        }
    }

    function particlesLoop(ts) {
        if (document.hidden || prefersReducedMotion) {
            rafId = null;
            return;
        }
        const dt = lastTs ? Math.min(0.05, (ts - lastTs) / 1000) : 0.016;
        lastTs = ts;
        drawParticlesFrame(dt, true);
        rafId = window.requestAnimationFrame(particlesLoop);
    }

    function startParticlesLoop() {
        if (!canvas || !ctx || rafId !== null || document.hidden) return;
        if (prefersReducedMotion) {
            drawParticlesFrame(0, false);
            return;
        }
        lastTs = 0;
        rafId = window.requestAnimationFrame(particlesLoop);
    }

    function stopParticlesLoop() {
        if (rafId !== null) {
            window.cancelAnimationFrame(rafId);
            rafId = null;
        }
    }

    function setupParticlesCanvas() {
        canvas = document.getElementById('hudParticlesCanvas');
        if (!canvas) {
            const backdrop = document.querySelector('.hud-backdrop');
            if (!backdrop) return;
            canvas = document.createElement('canvas');
            canvas.id = 'hudParticlesCanvas';
            canvas.className = 'hud-particles-canvas';
            canvas.setAttribute('aria-hidden', 'true');
            backdrop.appendChild(canvas);
        }
        ctx = canvas.getContext('2d', { alpha: true });
        if (!ctx) return;

        resizeCanvas();
        startParticlesLoop();

        let resizeTimer = null;
        window.addEventListener('resize', () => {
            if (resizeTimer) window.clearTimeout(resizeTimer);
            resizeTimer = window.setTimeout(() => {
                resizeCanvas();
                seedParticles();
            }, 140);
        }, { passive: true });

        document.addEventListener('visibilitychange', () => {
            if (document.hidden) {
                stopParticlesLoop();
            } else {
                startParticlesLoop();
            }
        });
    }

    // ----------------------------------------------------------------------
    // 2. CURSOR RADIAL SPOTLIGHT (--mx, --my)
    // ----------------------------------------------------------------------
    const SPOTLIGHT_SELECTOR = [
        '.hub-tile',
        '.card',
        '.telemetry-card',
        '.status-card',
        '.floor-metric-card',
        '.floor-card',
        '.projector-control-card',
        '.ytmusic-hero-card',
        '.admin-section',
        '.touch-tile',
        '.hud-spotlight'
    ].join(', ');

    let pendingPointerEvent = null;
    let pointerRaf = null;
    let activeSpotlightEl = null;

    function updateSpotlight() {
        pointerRaf = null;
        if (!pendingPointerEvent || prefersReducedMotion) return;

        const evt = pendingPointerEvent;
        pendingPointerEvent = null;

        const target = evt.target && evt.target.closest
            ? evt.target.closest(SPOTLIGHT_SELECTOR)
            : null;

        if (activeSpotlightEl && activeSpotlightEl !== target) {
            activeSpotlightEl.classList.remove('hud-spot-active');
        }
        activeSpotlightEl = target;

        if (!target) return;

        const rect = target.getBoundingClientRect();
        const x = evt.clientX - rect.left;
        const y = evt.clientY - rect.top;
        target.style.setProperty('--mx', `${x.toFixed(1)}px`);
        target.style.setProperty('--my', `${y.toFixed(1)}px`);
        target.classList.add('hud-spot-active');
    }

    function setupCursorSpotlight() {
        document.addEventListener('pointermove', (evt) => {
            if (prefersReducedMotion || evt.pointerType === 'touch') return;
            pendingPointerEvent = evt;
            if (pointerRaf === null) {
                pointerRaf = window.requestAnimationFrame(updateSpotlight);
            }
        }, { passive: true });

        document.addEventListener('pointerleave', () => {
            if (activeSpotlightEl) {
                activeSpotlightEl.classList.remove('hud-spot-active');
                activeSpotlightEl = null;
            }
        }, { passive: true });
    }

    // ----------------------------------------------------------------------
    // 3. ENERGY RIPPLE PULSE ON INTERACTIVE CONTROLS
    // ----------------------------------------------------------------------
    const RIPPLE_SELECTOR = [
        '.hub-tile',
        '.touch-tile',
        '.quick-btn',
        '.btn-primary',
        '.btn-header',
        '.btn-pill',
        '.btn-ctrl',
        '.btn-icon',
        '.tab-btn',
        '.btn-section-back',
        '.btn-inv-refresh',
        '.btn-inverter-refresh',
        '.quick-sec-btn',
        '.mic-hero-btn',
        '.radio-quick-btn',
        '.btn-media',
        '.speaker-choice-btn'
    ].join(', ');

    const AMBER_RIPPLE_SELECTOR = [
        '.hub-tile-inverter',
        '.inverter-card',
        '.inv-battery-hero',
        '.btn-inv-refresh',
        '.btn-inverter-refresh',
        '.active-light',
        '.hex-badge-amber'
    ].join(', ');

    function spawnRipple(target, clientX, clientY) {
        if (prefersReducedMotion || !target) return;
        const rect = target.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;

        const computed = window.getComputedStyle(target);
        if (computed.position === 'static') {
            target.style.position = 'relative';
        }
        if (computed.overflow === 'visible') {
            target.style.overflow = 'hidden';
        }

        const size = Math.max(rect.width, rect.height) * 1.45;
        const x = (clientX ? clientX - rect.left : rect.width / 2) - size / 2;
        const y = (clientY ? clientY - rect.top : rect.height / 2) - size / 2;

        const ripple = document.createElement('span');
        const isAmber = Boolean(target.matches(AMBER_RIPPLE_SELECTOR) || target.closest(AMBER_RIPPLE_SELECTOR));
        ripple.className = isAmber ? 'hud-ripple hud-ripple-amber' : 'hud-ripple';
        ripple.style.width = `${size}px`;
        ripple.style.height = `${size}px`;
        ripple.style.left = `${x}px`;
        ripple.style.top = `${y}px`;
        ripple.setAttribute('aria-hidden', 'true');

        target.appendChild(ripple);
        window.setTimeout(() => {
            if (ripple.parentNode) {
                ripple.parentNode.removeChild(ripple);
            }
        }, 680);
    }

    function setupRipples() {
        document.addEventListener('pointerdown', (evt) => {
            if (prefersReducedMotion || evt.button > 0) return;
            const target = evt.target && evt.target.closest
                ? evt.target.closest(RIPPLE_SELECTOR)
                : null;
            if (!target || target.disabled || target.classList.contains('tile-disabled')) return;
            spawnRipple(target, evt.clientX, evt.clientY);
        }, { passive: true });
    }

    // ----------------------------------------------------------------------
    // 4. PUBLIC API FOR MICRO-WIDGETS (Equalizer / Radar Pulse)
    // ----------------------------------------------------------------------
    window.SmartGarageHUD = {
        setEqualizerActive(isActive) {
            document.querySelectorAll('.hud-equalizer').forEach((eq) => {
                eq.classList.toggle('is-playing', Boolean(isActive));
            });
        },
        pulseRadar() {
            document.querySelectorAll('.hud-radar').forEach((radar) => {
                radar.classList.remove('is-pinging');
                // Примусовий перерахунок стилю для перезапуску анімації
                void radar.offsetWidth;
                radar.classList.add('is-pinging');
                window.setTimeout(() => radar.classList.remove('is-pinging'), 900);
            });
        }
    };

    // ----------------------------------------------------------------------
    // BOOTSTRAP
    // ----------------------------------------------------------------------
    function boot() {
        setupParticlesCanvas();
        setupCursorSpotlight();
        setupRipples();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
