/* mogmux docs: interactive 6-up grid demo, code copy buttons, mobile menu, and scroll ruler. */
(function () {
  'use strict';
  var d = document;

  /* ---------- code copy buttons ---------- */
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve, reject) {
      var ta = d.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.top = '-100px';
      d.body.appendChild(ta);
      ta.select();
      try { d.execCommand('copy') ? resolve() : reject(); } catch (e) { reject(e); }
      d.body.removeChild(ta);
    });
  }

  Array.prototype.forEach.call(d.querySelectorAll('figure.code'), function (fig) {
    var bar = fig.querySelector('.code-bar');
    var code = fig.querySelector('code');
    if (!bar || !code) { return; }
    var btn = d.createElement('button');
    btn.type = 'button';
    btn.className = 'copy';
    btn.textContent = 'copy';
    btn.setAttribute('aria-label', 'Copy snippet');
    var timer;
    btn.addEventListener('click', function () {
      var text = code.textContent.replace(/\n+$/, '');
      copyText(text).then(function () { flash('copied', true); }, function () { flash('failed', false); });
    });
    function flash(label, ok) {
      btn.textContent = label;
      btn.classList.toggle('done', ok);
      clearTimeout(timer);
      timer = setTimeout(function () { btn.textContent = 'copy'; btn.classList.remove('done'); }, 1600);
    }
    bar.appendChild(btn);
  });

  /* ---------- interactive zellij grid simulator ---------- */
  var gridEl = d.getElementById('zgrid-frame');
  var cmdEl = d.getElementById('sim-cli-cmd');
  var compactEl = d.getElementById('zgrid-compact-stats');
  if (gridEl) {
    var AGENT_META = {
      agy: { emoji: '\ud83d\udd35', ascii: 'AGY' },
      claude: { emoji: '\ud83d\udfe0', ascii: 'CC' },
      codex: { emoji: '\ud83d\udfe2', ascii: 'CDX' }
    };
    var STATUS_ORDER = ['working', 'idle', 'waiting'];
    var STATUS_GLYPH = { working: '\u25cf', idle: '\u2713', waiting: '!' };

    var PRESETS = {
      '3x2': {
        cols: 3,
        cmd: 'mog',
        panes: [
          { agent: 'agy', status: 'working', title: 'stripe webhook fix', prompt: '> retry idempotency key', detail: 'editing webhooks.py' },
          { agent: 'agy', status: 'idle', title: 'oauth token cache', prompt: '> tests passed (14/14)', detail: 'awaiting prompt' },
          { agent: 'agy', status: 'working', title: 'sql index audit', prompt: '> EXPLAIN ANALYZE', detail: 'scanning orders_idx' },
          { agent: 'claude', status: 'idle', title: 'pharmacist call mvp', prompt: '> bridge verified', detail: 'awaiting prompt' },
          { agent: 'claude', status: 'waiting', title: 'approve bash', prompt: '? run pytest -q', detail: 'waiting on you (header flashes)' },
          { agent: 'claude', status: 'working', title: 'zellij layout kdl', prompt: '> updating layout.py', detail: 'running unit tests' }
        ]
      },
      '5up': {
        rows: [2, 3],
        cmd: 'mog balance  # 5 panes -> 2 + 3',
        panes: [
          { agent: 'agy', status: 'working', title: 'stripe webhook fix', prompt: '> retry idempotency key', detail: 'top row (50% / 50%)' },
          { agent: 'agy', status: 'idle', title: 'oauth token cache', prompt: '> tests passed (14/14)', detail: 'top row (50% / 50%)' },
          { agent: 'claude', status: 'idle', title: 'pharmacist call mvp', prompt: '> bridge verified', detail: 'bottom row (33%)' },
          { agent: 'claude', status: 'waiting', title: 'approve bash', prompt: '? run pytest -q', detail: 'waiting on you (header flashes)' },
          { agent: 'claude', status: 'working', title: 'zellij layout kdl', prompt: '> updating layout.py', detail: 'bottom row (33%)' }
        ]
      },
      '2x2': {
        cols: 2,
        cmd: 'mog --agents agy:2,claude:2 --cols 2',
        panes: [
          { agent: 'agy', status: 'working', title: 'stripe webhook fix', prompt: '> retry idempotency key', detail: 'editing webhooks.py' },
          { agent: 'agy', status: 'idle', title: 'oauth token cache', prompt: '> tests passed (14/14)', detail: 'awaiting prompt' },
          { agent: 'claude', status: 'waiting', title: 'approve bash', prompt: '? run pytest -q', detail: 'waiting for permission' },
          { agent: 'claude', status: 'working', title: 'zellij layout kdl', prompt: '> updating layout.py', detail: 'running unit tests' }
        ]
      },
      'mix': {
        cols: 3,
        cmd: 'mog --agents agy:2,claude:2,codex:2 --cols 3',
        panes: [
          { agent: 'agy', status: 'working', title: 'stripe webhook fix', prompt: '> retry idempotency key', detail: 'editing webhooks.py' },
          { agent: 'agy', status: 'idle', title: 'oauth token cache', prompt: '> tests passed (14/14)', detail: 'awaiting prompt' },
          { agent: 'claude', status: 'working', title: 'zellij layout kdl', prompt: '> updating layout.py', detail: 'running unit tests' },
          { agent: 'claude', status: 'waiting', title: 'approve bash', prompt: '? run pytest -q', detail: 'waiting for permission' },
          { agent: 'codex', status: 'idle', title: 'docker build cache', prompt: '> image pushed', detail: 'awaiting prompt' },
          { agent: 'codex', status: 'working', title: 'grpc retry loop', prompt: '> patching client.go', detail: 'running go test' }
        ]
      }
    };

    var SAMPLE_PROMPTS = [
      { prompt: '> add rate limit to /v1/calls', title: 'api rate limiter' },
      { prompt: '> fix safari audio worklet crash', title: 'safari audio fix' },
      { prompt: '> migrate session store to sqlite', title: 'sqlite session store' },
      { prompt: '> tighten kdl quote escaping', title: 'kdl quote escape' }
    ];

    var currentLayout = '3x2';
    var badgeStyle = 'emoji';
    var tintOn = false;
    var flashOn = false;
    var panesState = PRESETS['3x2'].panes.map(function (p) { return Object.assign({}, p); });
    var promptCursor = 0;
    var promptTimer = null;

    function formatTitle(pane, isFlashFrame) {
      if (pane.status === 'waiting' && isFlashFrame) {
        var alertPrefix = badgeStyle === 'emoji' ? '\ud83d\udd34 WAIT !' : '[!!] WAIT !';
        return '<span class="zpane-glyph">' + alertPrefix + '</span>' +
          '<span class="zpane-title">' + pane.title + '</span>';
      }
      var meta = AGENT_META[pane.agent] || AGENT_META.claude;
      var glyph = STATUS_GLYPH[pane.status] || '\u25cf';
      var badgeHtml = '';
      if (badgeStyle === 'emoji') {
        badgeHtml = '<span class="zpane-badge">' + meta.emoji + '</span>';
      } else if (badgeStyle === 'ascii') {
        badgeHtml = '<span class="zpane-badge">[' + meta.ascii + ']</span>';
      }
      return badgeHtml +
        '<span class="zpane-glyph">' + glyph + '</span>' +
        '<span class="zpane-title">' + pane.title + '</span>';
    }

    function makePaneEl(pane, idx) {
      var btn = d.createElement('button');
      btn.type = 'button';
      var isFlashing = pane.status === 'waiting' && flashOn;
      btn.className = 'zpane' + (isFlashing ? ' flashing' : '');
      btn.setAttribute('data-agent', pane.agent);
      btn.setAttribute('data-status', pane.status);
      btn.setAttribute('data-pane-idx', String(idx));
      btn.setAttribute('aria-label', pane.agent + ' pane ' + (idx + 1) + ', ' + pane.status + ', ' + pane.title + '. Click to cycle status.');
      btn.innerHTML =
        '<div class="zpane-head">' + formatTitle(pane, isFlashing) + '</div>' +
        '<div class="zpane-body">' +
          '<div class="prompt">' + pane.prompt + '</div>' +
          '<div class="detail">' + pane.detail + '</div>' +
          '<div class="state-tag">state: ' + pane.status + ' (click to cycle)</div>' +
        '</div>';
      btn.addEventListener('click', function () {
        var nextIdx = (STATUS_ORDER.indexOf(pane.status) + 1) % STATUS_ORDER.length;
        pane.status = STATUS_ORDER[nextIdx];
        if (pane.status === 'waiting') {
          pane.detail = 'waiting on you (header flashes)';
        } else if (pane.status === 'working') {
          pane.detail = 'running background turn';
        } else {
          pane.detail = 'awaiting prompt';
        }
        renderGrid();
      });
      return btn;
    }

    function renderGrid() {
      var preset = PRESETS[currentLayout];
      gridEl.setAttribute('data-tint', tintOn ? 'on' : 'off');
      if (cmdEl) { cmdEl.textContent = '$ ' + preset.cmd; }

      var counts = { working: 0, idle: 0, waiting: 0 };
      gridEl.innerHTML = '';

      if (preset.rows) {
        gridEl.className = 'zgrid-frame rows-mode';
        var cursor = 0;
        preset.rows.forEach(function (rowCols) {
          var rowEl = d.createElement('div');
          rowEl.className = 'zgrid-row cols-' + rowCols;
          for (var i = 0; i < rowCols && cursor < panesState.length; i++) {
            var pane = panesState[cursor];
            counts[pane.status] = (counts[pane.status] || 0) + 1;
            rowEl.appendChild(makePaneEl(pane, cursor));
            cursor += 1;
          }
          gridEl.appendChild(rowEl);
        });
      } else {
        gridEl.className = 'zgrid-frame cols-' + preset.cols;
        panesState.forEach(function (pane, idx) {
          counts[pane.status] = (counts[pane.status] || 0) + 1;
          gridEl.appendChild(makePaneEl(pane, idx));
        });
      }

      if (compactEl) {
        compactEl.textContent = counts.working + ' working | ' + counts.waiting + ' waiting | ' + counts.idle + ' idle';
      }
    }

    function tickFlash() {
      flashOn = !flashOn;
      Array.prototype.forEach.call(gridEl.querySelectorAll('.zpane[data-status="waiting"]'), function (el) {
        var idx = parseInt(el.getAttribute('data-pane-idx'), 10);
        var pane = panesState[idx];
        if (!pane) { return; }
        el.classList.toggle('flashing', flashOn);
        var head = el.querySelector('.zpane-head');
        if (head) { head.innerHTML = formatTitle(pane, flashOn); }
      });
    }
    setInterval(tickFlash, 700);

    Array.prototype.forEach.call(d.querySelectorAll('[data-sim-layout]'), function (btn) {
      btn.addEventListener('click', function () {
        currentLayout = btn.getAttribute('data-sim-layout');
        panesState = PRESETS[currentLayout].panes.map(function (p) { return Object.assign({}, p); });
        Array.prototype.forEach.call(d.querySelectorAll('[data-sim-layout]'), function (b) {
          b.setAttribute('aria-pressed', b === btn ? 'true' : 'false');
        });
        renderGrid();
      });
    });

    Array.prototype.forEach.call(d.querySelectorAll('[data-sim-badge]'), function (btn) {
      btn.addEventListener('click', function () {
        badgeStyle = btn.getAttribute('data-sim-badge');
        Array.prototype.forEach.call(d.querySelectorAll('[data-sim-badge]'), function (b) {
          b.setAttribute('aria-pressed', b === btn ? 'true' : 'false');
        });
        renderGrid();
      });
    });

    var tintBtn = d.getElementById('sim-tint-btn');
    if (tintBtn) {
      tintBtn.addEventListener('click', function () {
        tintOn = !tintOn;
        tintBtn.setAttribute('aria-pressed', tintOn ? 'true' : 'false');
        tintBtn.textContent = 'pane tint: ' + (tintOn ? 'on' : 'off');
        renderGrid();
      });
    }

    var simRunBtn = d.getElementById('sim-prompt-btn');
    if (simRunBtn) {
      simRunBtn.addEventListener('click', function () {
        clearTimeout(promptTimer);
        var sample = SAMPLE_PROMPTS[promptCursor % SAMPLE_PROMPTS.length];
        var target = panesState[promptCursor % panesState.length];
        promptCursor += 1;
        target.status = 'working';
        target.prompt = sample.prompt;
        target.detail = 'summarizing prompt in background...';
        renderGrid();
        promptTimer = setTimeout(function () {
          target.title = sample.title;
          target.detail = 'worker updated title (~480ms)';
          renderGrid();
        }, 500);
      });
    }

    renderGrid();
  }

  /* ---------- mobile menu ---------- */
  var menu = d.querySelector('details.menu');
  if (menu) {
    d.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && menu.open) { menu.open = false; menu.querySelector('summary').focus(); }
    });
    d.addEventListener('click', function (e) {
      if (menu.open && !menu.contains(e.target)) { menu.open = false; }
    });
  }

  /* ---------- statusline scroll ruler ---------- */
  var ruler = d.getElementById('ruler');
  if (ruler) {
    var ticking = false;
    var update = function () {
      ticking = false;
      var el = d.documentElement;
      var max = el.scrollHeight - window.innerHeight;
      var y = window.pageYOffset || el.scrollTop;
      var label;
      if (max <= 4) { label = 'All'; }
      else if (y <= 2) { label = 'Top'; }
      else if (y >= max - 2) { label = 'Bot'; }
      else { label = Math.round(y / max * 100) + '%'; }
      ruler.textContent = label;
    };
    window.addEventListener('scroll', function () {
      if (!ticking) { ticking = true; window.requestAnimationFrame(update); }
    }, { passive: true });
    window.addEventListener('resize', update);
    update();
  }
})();
