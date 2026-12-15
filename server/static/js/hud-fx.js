/* ==========================================================================
   Smart Garage — Refined HUD FX Engine (hud-fx.js) v1.0.0
   Легкий, спокійний модуль ефектів для / та /dashboard:
   - Невагомий canvas-шар рідких мікро-частинок (низька прозорість, пауза при hidden)
   - Делікатне hover-підсвічування карток (--mx, --my)
   - Стриманий тактильний ripple-відгук при кліку/тапі
   - Хелпер SmartGarageHUD.updateBatteryDonut() для кругового індикатора АКБ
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
    // 1. ULTRA-LIGHTWEIGHT AMBIENT PARTICLES (low opacity, serene)
    // ----------------------------------------------------------------------
    let canvas = null;
    let ctx = null;
    let width = 0;
    let height = 0;
    let dpr = 1;
    let particles = [];
    let rafId = null;
    let lastTs = 0;

    function createParticle(kind, initialSpawn) {
        const w = Math.max(width, 320);
        const h = Math.max(height, 320);
        const isAmber = kind === 'amber';

        return {
            kind: isAmber ? 'amber' : 'cyan',
            x: isAmber ? w * (0.55 + Math.random() * 0.45) : Math.random() * w,
            y: initialSpawn
                ? (isAmber ? h * (0.72 + Math.random() * 0.28) : Math.random() * h)
                : h + Math.random() * 20,
            vx: (Math.random() - 0.5) * 4,
            vy: -(3 + Math.random() * 6),
            size: 0.9 + Math.random() * 1.1,
            alpha: isAmber ? (0.10 + Math.random() * 0.14) : (0.07 + Math.random() * 0.12),
            phase: Math.random() * Math.PI * 2,
            twinkleSpeed: 0.6 + Math.random() * 0.9
        };
    }

    function seedParticles() {
        const isCompact = width < 768;
        const cyanCount = isCompact ? 7 : 12;
        const amberCount = isCompact ? 4 : 6;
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
            ctx.clearRect(0, 0, width, height);
        }
    }

    function drawParticlesFrame(dt, animate) {
        if (!ctx) return;
        ctx.clearRect(0, 0, width, height);
        if (prefersReducedMotion) return;

        const timeSec = performance.now() * 0.001;
        for (let i = 0; i < particles.length; i += 1) {
            const p = particles[i];
            if (animate) {
                p.x += (p.vx + Math.sin(timeSec * p.twinkleSpeed + p.phase) * 2) * dt;
                p.y += p.vy * dt;
                if (p.y < -12 || p.x < -16 || p.x > width + 16) {
                    particles[i] = createParticle(p.kind, false);
                    continue;
                }
            }

            const twinkle = 0.65 + 0.35 * Math.sin(timeSec * p.twinkleSpeed + p.phase);
            const alpha = Math.max(0.02, Math.min(0.24, p.alpha * twinkle));
            const colorBase = p.kind === 'amber' ? '245, 176, 65' : '56, 224, 245';

            ctx.fillStyle = `rgba(${colorBase}, ${alpha.toFixed(3)})`;
            ctx.beginPath();
            ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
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
        if (!canvas || !ctx || rafId !== null || document.hidden || prefersReducedMotion) return;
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
            }, 160);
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
    // 2. SUBTLE CURSOR SPOTLIGHT (--mx, --my)
    // ----------------------------------------------------------------------
    const SPOTLIGHT_SELECTOR = [
        '.hub-tile',
        '.kpi-card',
        '.hud-card',
        '.card',
        '.touch-zone-card',
        '.floor-metric-card',
        '.floor-card',
        '.touch-tile'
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
        target.style.setProperty('--mx', `${(evt.clientX - rect.left).toFixed(1)}px`);
        target.style.setProperty('--my', `${(evt.clientY - rect.top).toFixed(1)}px`);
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
    // 3. SUBTLE TAP/CLICK RIPPLE
    // ----------------------------------------------------------------------
    const RIPPLE_SELECTOR = [
        '.hub-tile',
        '.touch-tile',
        '.touch-zone-card',
        '.btn-amber-outline',
        '.btn-primary',
        '.btn-section-back',
        '.btn-inv-refresh',
        '.btn-inverter-refresh',
        '.mic-hero-btn'
    ].join(', ');

    const AMBER_RIPPLE_SELECTOR = [
        '.hub-tile-inverter',
        '.inverter-card',
        '.inv-battery-hero',
        '.btn-amber-outline',
        '.btn-inv-refresh',
        '.btn-inverter-refresh',
        '.touch-zone-amber'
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

        const size = Math.max(rect.width, rect.height) * 1.25;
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
        }, 580);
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
    // 4. PUBLIC API (Equalizer, Donut Ring Updater, No-Op Safe Radar)
    // ----------------------------------------------------------------------
    window.SmartGarageHUD = {
        setEqualizerActive(isActive) {
            document.querySelectorAll('.hud-equalizer').forEach((eq) => {
                eq.classList.toggle('is-playing', Boolean(isActive));
            });
        },
        pulseRadar() {
            // Збережено для зворотної сумісності без зайвого візуального шуму
        },
        updateBatteryDonut(arcEl, valueEl, pct, isLow) {
            const radius = arcEl ? Number(arcEl.getAttribute('r') || 32) : 32;
            const circumference = 2 * Math.PI * radius;
            const hasVal = pct !== null && pct !== undefined && !Number.isNaN(Number(pct));
            const clamped = hasVal ? Math.max(0, Math.min(100, Number(pct))) : 0;

            if (arcEl) {
                arcEl.style.strokeDasharray = `${circumference.toFixed(2)}`;
                const offset = circumference * (1 - clamped / 100);
                arcEl.style.strokeDashoffset = `${offset.toFixed(2)}`;
                arcEl.classList.toggle('is-low', Boolean(isLow));
                arcEl.classList.toggle('is-ok', !isLow);
            }
            if (valueEl) {
                valueEl.textContent = hasVal ? `${Math.round(clamped)}%` : '--%';
            }
        }
    };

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
