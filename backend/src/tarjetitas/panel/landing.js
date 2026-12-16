/* ==========================================================================
   CARDS402 · Landing pública · Material 3 Expressive Motion
   Simulador en centavos, abanico 3D, demo MCP, scrollytelling AWS,
   doble candado, experiencia /t/{token} y máquina de escribir Shopify.
   ========================================================================== */
    (() => {
      const toastEl = document.getElementById('toast');
      let toastTimer;
      function showToast(msg) {
        toastEl.textContent = msg;
        toastEl.classList.add('show');
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => toastEl.classList.remove('show'), 2400);
      }

      const SAMPLE_PEOPLE = [
        { name: 'Sofía Hernández', wa: '8112345678' },
        { name: 'Diego Morales', wa: '5587654321' },
        { name: 'Valeria Cruz', wa: '3311223344' },
        { name: 'Mateo Aguilar', wa: '8123456789' },
        { name: 'Camila Ortiz', wa: '5511998877' }
      ];
      const FEE_PER_CARD = 0;

      function updateCalc() {
        const n = Math.max(1, Math.min(50, parseInt(document.getElementById('sim-n').value, 10) || 1));
        const totalMxn = Math.max(1, parseFloat(document.getElementById('sim-total').value) || 100);
        const totalCents = Math.round(totalMxn * 100);
        const base = Math.floor(totalCents / n);
        const rem = totalCents - base * n;

        const rowsEl = document.getElementById('sim-rows');
        let html = '';
        for (let i = 0; i < Math.min(n, 3); i++) {
          const cents = base + (i < rem ? 1 : 0);
          const p = SAMPLE_PEOPLE[i % SAMPLE_PEOPLE.length];
          html += `<div class="split-row"><div><span>${p.name}</span><span class="wa">${p.wa}</span></div><span class="amt">$${(cents / 100).toFixed(2)}</span></div>`;
        }
        if (n > 3) {
          html += `<div class="split-row" style="color:var(--text-3);font-size:12px;"><span>+ ${n - 3} destinatarios adicionales</span><span class="mono">$${(base / 100).toFixed(2)} c/u</span></div>`;
        }
        rowsEl.innerHTML = html;

        const fee = n * FEE_PER_CARD;
        document.getElementById('led-saldo').textContent = `$${(totalCents / 100).toFixed(2)} MXN`;
        document.getElementById('led-formula').textContent = `${n} × $${FEE_PER_CARD.toFixed(2)}`;
        document.getElementById('led-fee').textContent = `$${fee.toFixed(2)} MXN`;
        document.getElementById('led-codi').textContent = `$${(totalCents / 100).toFixed(2)} MXN`;
      }
      document.getElementById('sim-n').addEventListener('input', updateCalc);
      document.getElementById('sim-total').addEventListener('input', updateCalc);
      updateCalc();

      const PALETAS = [
        { name: 'Ciruela', base: '#29243B', alt: '#604455', accent: '#EFCA91' },
        { name: 'Bosque', base: '#063E38', alt: '#387962', accent: '#DCF497' },
        { name: 'Pétalo', base: '#FFDDD8', alt: '#F7A9AE', accent: '#9F2548' },
        { name: 'Noche', base: '#182454', alt: '#385EAE', accent: '#91E7FB' },
        { name: 'Arena', base: '#FAF0D8', alt: '#E6C697', accent: '#9E4D29' }
      ];
      function luminanciaHex(color) {
        const c = [1, 3, 5].map(i => {
          const v = parseInt(color.slice(i, i + 2), 16) / 255;
          return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
      }
      function tintaParaBase(base) { return luminanciaHex(base) < 0.179 ? '#FFFFFF' : '#000000'; }

      const lockEnv = document.getElementById('lock-env');
      const lockStore = document.getElementById('lock-store');
      const lockStatus = document.getElementById('lock-status');
      const lockTitle = document.getElementById('lock-status-title');
      const lockDesc = document.getElementById('lock-status-desc');
      if (lockEnv && lockStore && lockStatus) {
        function updateLocks() {
          const envOn = lockEnv.classList.contains('is-on');
          const storeOn = lockStore.classList.contains('is-on');
          const live = envOn && storeOn;
          lockEnv.setAttribute('aria-pressed', String(envOn));
          lockStore.setAttribute('aria-pressed', String(storeOn));
          lockStatus.classList.toggle('live', live);
          if (live) {
            lockTitle.textContent = 'Dinero real habilitado (piloto activo)';
            lockDesc.textContent = 'Ambos candados activos: permite cobro CoDi y emisión nativa dentro de los topes.';
          } else {
            lockTitle.textContent = 'Modo verificación (sin cobros)';
            lockDesc.textContent = 'Basta un candado apagado para bloquear cobros y dejar solo vista previa.';
          }
        }
        lockEnv.addEventListener('click', () => { lockEnv.classList.toggle('is-on'); updateLocks(); });
        lockStore.addEventListener('click', () => { lockStore.classList.toggle('is-on'); updateLocks(); });
        updateLocks();
      }

      const revealBtn = document.getElementById('btn-reveal-demo');
      const copyBtn = document.getElementById('btn-copy-demo');
      const phoneCode = document.getElementById('phone-code');
      const phoneStatus = document.getElementById('phone-status');
      let revealed = false;
      revealBtn.addEventListener('click', () => {
        revealed = !revealed;
        phoneCode.textContent = revealed ? 'CNUB-8421-9X3M-7K9Q' : '•••• •••• •••• 7K9Q';
        phoneStatus.textContent = revealed ? 'Código revelado vía POST /t/{token}/revelar (ejemplo ficticio).' : 'Código protegido hasta que pulses «Revelar código».';
        revealBtn.textContent = revealed ? 'Ocultar código' : 'Revelar código';
        copyBtn.disabled = !revealed;
      });
      copyBtn.addEventListener('click', () => {
        navigator.clipboard?.writeText('CNUB-8421-9X3M-7K9Q').catch(() => {});
        showToast('Código ficticio copiado al portapapeles');
      });

      /* ==================== MATERIAL 3 EXPRESSIVE MOTION ENGINE ==================== */
      const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

      // 1. M3 Ink Ripple on interactive controls
      document.querySelectorAll('.btn, .seg-pill, .pal-btn, .code-btns button, .mcp-tab').forEach(el => {
        el.classList.add('md-ripple');
        el.addEventListener('pointerdown', e => {
          if (reducedMotion) return;
          const rect = el.getBoundingClientRect();
          const size = Math.max(rect.width, rect.height);
          const ink = document.createElement('span');
          ink.className = 'md-ripple-ink';
          ink.style.width = ink.style.height = size + 'px';
          ink.style.left = (e.clientX - rect.left - size / 2) + 'px';
          ink.style.top = (e.clientY - rect.top - size / 2) + 'px';
          el.appendChild(ink);
          setTimeout(() => ink.remove(), 600);
        });
      });

      // 2. M3 Expressive Spring Fan Unfold + Interactive Card Focus
      const fanStage = document.querySelector('.fan-stage');
      if (fanStage) {
        if (reducedMotion) {
          fanStage.classList.add('md-fan-ready');
        } else {
          setTimeout(() => fanStage.classList.add('md-fan-ready'), 220);
        }
        const fanCards = fanStage.querySelectorAll('.fan-card');
        fanCards.forEach(card => {
          card.addEventListener('click', () => {
            const already = card.classList.contains('is-front');
            fanCards.forEach(c => c.classList.remove('is-front'));
            if (!already) card.classList.add('is-front');
          });
        });
      }

      // 3. M3 Scroll-Triggered Staggered Reveals
      const revealEls = document.querySelectorAll('.monetta-problem, .monetta-fact, .monetta-honest, .monetta-phone, .step-card, .bento-card, .priv-item, .calc-shell, .studio-controls, .phone-frame, .cta-box');
      if (!reducedMotion && 'IntersectionObserver' in window) {
        revealEls.forEach((el, idx) => {
          el.classList.add('md-reveal');
          el.style.setProperty('--stagger', `${(idx % 4) * 55}ms`);
        });
        const io = new IntersectionObserver(entries => {
          entries.forEach(entry => {
            if (entry.isIntersecting) {
              entry.target.classList.add('in-view');
              io.unobserve(entry.target);
            }
          });
        }, { threshold: 0.12 });
        revealEls.forEach(el => io.observe(el));
      }

      // 4. M3 Top Linear Reading Progress
      const progBar = document.getElementById('md-progress');
      window.addEventListener('scroll', () => {
        if (!progBar) return;
        const max = document.documentElement.scrollHeight - window.innerHeight;
        progBar.style.width = max > 0 ? `${Math.min(100, (window.scrollY / max) * 100)}%` : '0%';
      }, { passive: true });



      ['sim-n', 'sim-total'].forEach(id => {
        document.getElementById(id).addEventListener('input', () => {
          if (reducedMotion) return;
          const el = document.getElementById('led-codi');
          el.classList.remove('md-pop');
          void el.offsetWidth;
          el.classList.add('md-pop');
        });
      });

      revealBtn.addEventListener('click', () => {
        if (reducedMotion) return;
        phoneCode.classList.remove('unmasking');
        void phoneCode.offsetWidth;
        phoneCode.classList.add('unmasking');
      });

      // 6. Celular del hero: frames reales de las grabaciones MCP (Grokbot / Antigravity)
      const MCP_DEMOS = {
        grokbot: {
          title: 'Grokbot · MCP',
          src: 'Grabación real · Grok Bot',
          frames: [
            ['/assets/img/hero-grok-1.jpg', 'Abre Connect apps en Grok Bot.'],
            ['/assets/img/hero-grok-2.jpg', 'Add a custom connector: nombre CARDS402, tipo Remote HTTPS.'],
            ['/assets/img/hero-grok-3.jpg', 'Pega tu URL /mcp con token de comercio y pulsa Add plugin.'],
            ['/assets/img/hero-grok-4.jpg', 'CARDS402 queda Connected, listo para diseñar tarjetas.']
          ]
        },
        antigravity: {
          title: 'Antigravity · MCP',
          src: 'Grabación real · Gemini (Google)',
          frames: [
            ['/assets/img/hero-antigravity-1.jpg', 'Abre Inteligencia personalizada → Apps conectadas.'],
            ['/assets/img/hero-antigravity-2.jpg', 'Pega la URL de tu servidor MCP de CARDS402.'],
            ['/assets/img/hero-antigravity-3.jpg', 'Autoriza con el token MCP de tu comercio.'],
            ['/assets/img/hero-antigravity-4.jpg', 'Guarda la app: las herramientas de diseño quedan disponibles.']
          ]
        }
      };

      const mcpSlot = document.getElementById('mcp-video-slot');
      const mcpClientLabel = document.getElementById('phone-mcp-client');
      const mcpStepLabel = document.getElementById('phone-mcp-step');
      const mcpTabs = document.querySelectorAll('#mcp-switcher .mcp-tab');
      const mcpReduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      let mcpTimer = null;

      function renderMcpDemo(key) {
        const d = MCP_DEMOS[key];
        if (!d || !mcpSlot) return;
        if (mcpTimer) { clearInterval(mcpTimer); mcpTimer = null; }
        mcpClientLabel.textContent = d.title;
        mcpTabs.forEach(t => {
          const on = t.dataset.mcp === key;
          t.classList.toggle('active', on);
          t.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        mcpSlot.classList.add('has-frames');
        mcpSlot.innerHTML = `
          <div class="mcp-frames">
            ${d.frames.map((f, i) => `<img class="mcp-frame${i === 0 ? ' is-on' : ''}" src="${f[0]}" alt="${d.title}: ${f[1]}" width="320" height="560" ${i === 0 ? '' : 'loading="lazy"'} decoding="async">`).join('')}
          </div>
          <div class="mcp-frames-foot">
            <div class="mcp-frame-step" aria-live="polite"></div>
            <div class="mcp-frame-dots">
              ${d.frames.map((_, i) => `<button type="button" class="mcp-frame-dot${i === 0 ? ' is-on' : ''}" data-i="${i}" aria-label="Paso ${i + 1}"></button>`).join('')}
              <span class="mcp-frame-src">${d.src}</span>
            </div>
          </div>
        `;
        const imgs = mcpSlot.querySelectorAll('.mcp-frame');
        const dots = mcpSlot.querySelectorAll('.mcp-frame-dot');
        const stepEl = mcpSlot.querySelector('.mcp-frame-step');
        let cur = 0;
        function show(i) {
          cur = (i + d.frames.length) % d.frames.length;
          imgs.forEach((im, j) => im.classList.toggle('is-on', j === cur));
          dots.forEach((dt, j) => dt.classList.toggle('is-on', j === cur));
          stepEl.innerHTML = `<b>${String(cur + 1).padStart(2, '0')}</b>${d.frames[cur][1]}`;
          if (mcpStepLabel) mcpStepLabel.textContent = `Paso ${cur + 1}/${d.frames.length}`;
        }
        function start() {
          if (mcpReduced) return;
          if (mcpTimer) clearInterval(mcpTimer);
          mcpTimer = setInterval(() => show(cur + 1), 2800);
        }
        dots.forEach(dt => dt.addEventListener('click', () => { show(Number(dt.dataset.i)); start(); }));
        show(0);
        start();
      }

      mcpTabs.forEach(tab => tab.addEventListener('click', () => renderMcpDemo(tab.dataset.mcp)));
      renderMcpDemo('grokbot');

      const STEP_ORDER = ['s1', 's2', 's3', 's4', 's5', 's6', 'all'];
      const STEP_INDEX = { s1: 1, s2: 2, s3: 3, s4: 4, s5: 5, s6: 6, all: 7 };
      const STEP_COPY = {
        s1: {
          kicker: 'PASO 01 DE 06',
          title: 'Cotizar lote con centavos exactos',
          desc: 'El comercio pega filas en Shopify App Bridge; API Gateway enruta a Lambda App, que reparte centavos exactos y guarda la intención con Idempotency-Key en DynamoDB.'
        },
        s2: {
          kicker: 'PASO 02 DE 06',
          title: 'Un solo push CoDi vía pey',
          desc: 'Lambda App envía POST /codi/pn por el saldo exacto de las tarjetas de CARDS402 (0% comisión). Ante timeout deja cobro_incierto y concilia con GET /transaction/{id} antes de reintentar.'
        },
        s3: {
          kicker: 'PASO 03 DE 06',
          title: 'Webhook firmado y transacción atómica',
          desc: 'pey notifica codi.pn.payment_received; PeyWebhook valida la firma Standard Webhooks sobre bytes originales (Secrets Manager) y registra cobro + trabajo en TransactWrite de DynamoDB.'
        },
        s4: {
          kicker: 'PASO 04 DE 06',
          title: 'Emisión nativa sin tocar tu catálogo',
          desc: 'PeyWebhook dispara a Lambda Emisor, que crea las tarjetas en Shopify Admin API con giftCardCreate (solo scope write_gift_cards) y recupera fallos parciales sin volver a cobrar.'
        },
        s5: {
          kicker: 'PASO 05 DE 06',
          title: 'Entrega asistida y enlace privado /t/{token}',
          desc: 'El destinatario abre su enlace móvil enviado por WhatsApp; Lambda Tarjeta sirve el diseño inmutable de LOTE# y revela el código bajo demanda con no-store y noindex.'
        },
        s6: {
          kicker: 'PASO 06 DE 06',
          title: 'MCP Diseñador aislado sin permisos de pago',
          desc: 'ChatGPT, Grokbot o Antigravity llaman POST /mcp (Bearer). La Lambda McpDisenador solo escribe borradores en MCP_BORRADOR y nunca puede crear lotes, cobrar ni emitir tarjetas.'
        },
        all: {
          kicker: 'FLUJO COMPLETO · 6 DE 6',
          title: '1 pago CoDi · 3 tarjetas · 0 duplicados',
          desc: 'Todos los flujos activos sobre API Gateway, 5 Lambdas Python 3.12 ARM64, DynamoDB atómico y Secrets Manager en us-east-2.'
        }
      };

      const commScrolly = document.getElementById('comm-scrolly');
      const commSvg = document.getElementById('comm-svg');
      const commCopy = document.getElementById('comm-narrative-copy');
      const commKicker = document.getElementById('comm-step-kicker');
      const commTitle = document.getElementById('comm-step-title');
      const commDesc = document.getElementById('comm-step-desc');
      const commRail = document.getElementById('comm-rail-fill');
      const commHint = document.getElementById('comm-scroll-hint');
      const commBtns = document.querySelectorAll('#comm-filters .comm-filter');
      const commMobile = document.getElementById('comm-mobile-flow');
      const commMobileCards = document.querySelectorAll('#comm-mobile-flow .cm-step-card');

      if (commSvg && commBtns.length) {
        const stepItems = commSvg.querySelectorAll('.flow-group, .node-group');
        let currentStep = 's1';

        function applyStep(step) {
          currentStep = step;
          const activeNum = STEP_INDEX[step] || 1;
          commBtns.forEach(b => {
            const bNum = STEP_INDEX[b.dataset.step] || 7;
            b.classList.toggle('active', b.dataset.step === step);
            b.classList.toggle('is-past', step !== 'all' && b.dataset.step !== 'all' && bNum < activeNum);
          });

          if (step === 'all') {
            commSvg.classList.remove('filtering');
            stepItems.forEach(el => { el.classList.remove('is-on', 'is-past'); });
            if (commMobile) {
              commMobile.classList.remove('filtering');
              commMobileCards.forEach(c => c.classList.remove('is-on', 'is-past'));
            }
          } else {
            commSvg.classList.add('filtering');
            stepItems.forEach(el => {
              const list = (el.dataset.steps || '').split(' ').filter(Boolean);
              const isCurrent = list.includes(step);
              const isPast = !isCurrent && list.some(s => (STEP_INDEX[s] || 99) < activeNum);
              el.classList.toggle('is-on', isCurrent);
              el.classList.toggle('is-past', isPast);
            });
            if (commMobile) {
              commMobile.classList.add('filtering');
              commMobileCards.forEach(c => {
                const cNum = STEP_INDEX[c.dataset.step] || 99;
                c.classList.toggle('is-on', c.dataset.step === step);
                c.classList.toggle('is-past', cNum < activeNum);
              });
            }
          }

          const info = STEP_COPY[step];
          if (info && commKicker && commTitle && commDesc) {
            commKicker.textContent = info.kicker;
            commTitle.textContent = info.title;
            commDesc.textContent = info.desc;
            if (commCopy) {
              commCopy.style.animation = 'none';
              void commCopy.offsetWidth;
              commCopy.style.animation = '';
            }
          }
          if (commRail) commRail.style.width = ((activeNum / STEP_ORDER.length) * 100).toFixed(1) + '%';
          if (commHint) commHint.textContent = step === 'all' ? 'Recorrido completo ✓' : 'Desliza para avanzar ↓';
        }

        function scrollToStep(step) {
          const idx = STEP_ORDER.indexOf(step);
          if (!commScrolly || window.innerWidth <= 820 || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
            applyStep(step);
            return;
          }
          const rect = commScrolly.getBoundingClientRect();
          const startY = window.scrollY + rect.top - 64;
          const scrollable = Math.max(1, commScrolly.offsetHeight - (window.innerHeight - 64));
          const targetProgress = (idx + 0.35) / STEP_ORDER.length;
          window.scrollTo({ top: startY + scrollable * Math.min(0.98, targetProgress), behavior: 'smooth' });
        }

        commBtns.forEach(btn => btn.addEventListener('click', () => scrollToStep(btn.dataset.step)));
        commMobileCards.forEach(card => card.addEventListener('click', () => applyStep(card.dataset.step)));

        let ticking = false;
        function syncFromScroll() {
          ticking = false;
          if (!commScrolly || window.innerWidth <= 820 || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
          const rect = commScrolly.getBoundingClientRect();
          const scrollable = Math.max(1, commScrolly.offsetHeight - (window.innerHeight - 64));
          const traveled = Math.min(Math.max(0, 64 - rect.top), scrollable);
          const progress = traveled / scrollable;
          const idx = Math.min(STEP_ORDER.length - 1, Math.floor(progress * STEP_ORDER.length));
          const nextStep = STEP_ORDER[idx];
          if (nextStep !== currentStep) applyStep(nextStep);
          if (commRail) commRail.style.width = Math.max(8, progress * 100).toFixed(1) + '%';
        }

        window.addEventListener('scroll', () => {
          if (!ticking) {
            ticking = true;
            requestAnimationFrame(syncFromScroll);
          }
        }, { passive: true });

        applyStep('s1');
      }

      // 7. Shopify 1:1 SVG Wordmark Typewriter (types s -> h -> o -> p -> i -> f -> y one by one)
      const shopLockup = document.getElementById('shopify-type-lockup');
      const shopChars = Array.from(document.querySelectorAll('#shopify-type-lockup .shop-ch'));
      const shopCaret = document.getElementById('shopify-caret');
      if (shopChars.length) {
        let shopTimers = [];
        function clearShopTimers() {
          shopTimers.forEach(t => clearTimeout(t));
          shopTimers = [];
        }
        function runShopifyTypewriter() {
          clearShopTimers();
          if (reducedMotion) {
            shopChars.forEach(el => el.classList.add('is-typed'));
            return;
          }
          shopChars.forEach(el => el.classList.remove('is-typed'));
          if (shopCaret) {
            shopCaret.classList.remove('is-done');
            shopCaret.style.transform = 'translateX(0px)';
          }
          const cadence = [180, 115, 105, 110, 95, 105, 115];
          let elapsed = 220;
          shopChars.forEach((el, idx) => {
            elapsed += cadence[idx] || 110;
            shopTimers.push(setTimeout(() => {
              el.classList.add('is-typed');
              if (shopCaret) {
                const rx = parseFloat(el.dataset.rx || '0');
                shopCaret.style.transform = `translateX(${rx + 8}px)`;
              }
              if (idx === shopChars.length - 1 && shopCaret) {
                shopTimers.push(setTimeout(() => shopCaret.classList.add('is-done'), 420));
              }
            }, elapsed));
          });
        }
        runShopifyTypewriter();
        if (shopLockup) shopLockup.addEventListener('click', runShopifyTypewriter);
      }
})();
