/* mogmux interactive showcase: grid simulator, floating popups, pony splash & Atari SFX. */
(function () {
  'use strict';
  var d = document;
  var SFX = window.AtariSFX || {
    unlock: function () {},
    setEnabled: function () { return false; },
    isEnabled: function () { return false; },
    tick: function () {},
    hoverTick: function () {},
    clickClear: function () {},
    doneChime: function () {},
    waitingAlert: function () {},
    rightClickClear: function () {},
    balanceSnap: function () {},
    popupOpen: function () {},
    popupClose: function () {},
    wisprDictate: function () {},
    splashIntro: function () {}
  };

  function escHtml(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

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
      SFX.tick();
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
  var overlayEl = d.getElementById('zgrid-overlay');
  var cmdEl = d.getElementById('sim-cli-cmd');
  var compactEl = d.getElementById('zgrid-compact-stats');
  var tabLabelEl = d.getElementById('zgrid-tab-label');

  if (gridEl) {
    var AGENT_META = {
      agy: { emoji: '\ud83d\udd35', ascii: 'AGY' },
      claude: { emoji: '\ud83d\udfe0', ascii: 'CC' },
      codex: { emoji: '\ud83d\udfe2', ascii: 'CDX' }
    };
    var STATUS_GLYPH = { working: '\u25cf', idle: '\u2713', done: '\u2713', waiting: '!', fresh: '\u25cb' };

    var PRESETS = {
      '3x2': {
        cols: 3,
        cmd: 'mog  # 6-up grid + click-only light attention',
        panes: [
          { id: 0, agent: 'agy', status: 'working', title: 'stripe webhook fix', branch: 'feat-pay*', age: '42s', prompt: '> retry idempotency key', detail: 'editing webhooks.py' },
          { id: 1, agent: 'agy', status: 'done', title: 'oauth token cache', branch: '', age: '1m', prompt: '> tests passed (14/14)', detail: 'cool white READY until you click' },
          { id: 2, agent: 'agy', status: 'working', title: 'sql index audit', branch: '', age: '3m', prompt: '> EXPLAIN ANALYZE', detail: 'scanning orders_idx' },
          { id: 3, agent: 'claude', status: 'idle', title: 'pharmacist call mvp', branch: '', age: '6m \u23f3', prompt: '> bridge verified', detail: 'stalled idle (click to toggle)' },
          { id: 4, agent: 'claude', status: 'waiting', title: 'approve bash', branch: 'fix-ci*', age: '18s', prompt: '? run pytest -q', detail: 'warm white WAIT ! (flashes until answered)' },
          { id: 5, agent: 'claude', status: 'fresh', title: 'new session', branch: '', age: '-', prompt: '/clear', detail: 'right-click any pane for /clear' }
        ]
      },
      '5up': {
        rows: [2, 3],
        cmd: 'mog balance  # 5 panes -> 2 + 3 equal rows',
        panes: [
          { id: 0, agent: 'agy', status: 'working', title: 'stripe webhook fix', branch: 'feat-pay*', age: '42s', prompt: '> retry idempotency key', detail: 'top row (50%)' },
          { id: 1, agent: 'agy', status: 'done', title: 'oauth token cache', branch: '', age: '1m', prompt: '> tests passed (14/14)', detail: 'cool white READY (50%)' },
          { id: 2, agent: 'claude', status: 'idle', title: 'pharmacist call mvp', branch: '', age: '6m', prompt: '> bridge verified', detail: 'bottom row (33%)' },
          { id: 3, agent: 'claude', status: 'waiting', title: 'approve bash', branch: '', age: '18s', prompt: '? run pytest -q', detail: 'warm white WAIT ! (33%)' },
          { id: 4, agent: 'claude', status: 'working', title: 'zellij layout kdl', branch: '', age: '12s', prompt: '> updating layout.py', detail: 'bottom row (33%)' }
        ]
      },
      '2x2': {
        cols: 2,
        cmd: 'mog --agents agy:2,claude:2 --cols 2',
        panes: [
          { id: 0, agent: 'agy', status: 'working', title: 'stripe webhook fix', branch: 'feat-pay*', age: '42s', prompt: '> retry idempotency key', detail: 'editing webhooks.py' },
          { id: 1, agent: 'agy', status: 'done', title: 'oauth token cache', branch: '', age: '1m', prompt: '> tests passed (14/14)', detail: 'cool white READY' },
          { id: 2, agent: 'claude', status: 'waiting', title: 'approve bash', branch: '', age: '18s', prompt: '? run pytest -q', detail: 'waiting for permission' },
          { id: 3, agent: 'claude', status: 'working', title: 'zellij layout kdl', branch: '', age: '9s', prompt: '> updating layout.py', detail: 'running unit tests' }
        ]
      },
      'mix': {
        cols: 3,
        cmd: 'mog --agents agy:2,claude:2,codex:2 --cols 3',
        panes: [
          { id: 0, agent: 'agy', status: 'working', title: 'stripe webhook fix', branch: 'feat-pay*', age: '42s', prompt: '> retry idempotency key', detail: 'editing webhooks.py' },
          { id: 1, agent: 'agy', status: 'done', title: 'oauth token cache', branch: '', age: '1m', prompt: '> tests passed (14/14)', detail: 'cool white READY' },
          { id: 2, agent: 'claude', status: 'working', title: 'zellij layout kdl', branch: '', age: '15s', prompt: '> updating layout.py', detail: 'running unit tests' },
          { id: 3, agent: 'claude', status: 'waiting', title: 'approve bash', branch: 'fix-ci*', age: '18s', prompt: '? run pytest -q', detail: 'waiting for permission' },
          { id: 4, agent: 'codex', status: 'idle', title: 'docker build cache', branch: '', age: '4m', prompt: '> image pushed', detail: 'awaiting prompt' },
          { id: 5, agent: 'codex', status: 'working', title: 'grpc retry loop', branch: 'wt-grpc*', age: '29s', prompt: '> patching client.go', detail: 'running go test' }
        ]
      }
    };

    var WISPR_SAMPLES = [
      { prompt: '> add rate limit to /v1/calls', title: 'api rate limiter' },
      { prompt: '> fix safari audio worklet crash', title: 'safari audio fix' },
      { prompt: '> add homebrew tap and nix flake', title: 'brew and nix flake' },
      { prompt: '> keep done white until click', title: 'click-only white cue' }
    ];

    var currentLayout = '3x2';
    var badgeStyle = 'emoji';
    var tintOn = false;
    var hoverFocusOn = true;
    var flashOn = false;
    var focusedIdx = 0;
    var zoomedIdx = null;
    var activePopup = null; // 'top' | 'inbox' | 'focus' | 'splash' | null
    var focusQuery = '';
    var panesState = PRESETS['3x2'].panes.map(function (p) { return Object.assign({}, p); });
    var wisprCursor = 0;
    var wisprTimers = [];
    var splashTimers = [];
    var nextPaneId = 10;

    function clearTimers(list) {
      while (list.length) { clearTimeout(list.pop()); }
    }

    function computeRowGroups(count) {
      if (count <= 0) { return []; }
      if (count <= 3) { return [count]; }
      if (count === 4) { return [2, 2]; }
      if (count === 5) { return [2, 3]; }
      if (count === 6) { return [3, 3]; }
      var rows = [];
      var rem = count;
      while (rem > 0) {
        var take = Math.min(3, rem);
        if (rem === 4) { take = 2; }
        rows.push(take);
        rem -= take;
      }
      return rows;
    }

    function setCmdText(text) {
      if (cmdEl) { cmdEl.textContent = '$ ' + text; }
    }

    function formatTitle(pane, isFlashFrame) {
      if (pane.status === 'fresh') {
        return '<span class="zpane-glyph">\u25cb</span>' +
          '<span class="zpane-title">' + escHtml(pane.title || 'new session') + '</span>';
      }
      if (pane.status === 'waiting' && isFlashFrame) {
        var waitPrefix = badgeStyle === 'emoji' ? '\ud83d\udd34 WAIT !' : (badgeStyle === 'name' ? 'WAIT !' : '[!!] WAIT !');
        return '<span class="zpane-glyph">' + waitPrefix + '</span>' +
          '<span class="zpane-title">' + escHtml(pane.title) + '</span>';
      }
      if (pane.status === 'done' && isFlashFrame) {
        var readyPrefix = badgeStyle === 'emoji' ? '\ud83d\udfe1 READY \u00b7' : (badgeStyle === 'name' ? 'READY' : '[OK] READY');
        return '<span class="zpane-glyph">' + readyPrefix + '</span>' +
          '<span class="zpane-title">' + escHtml(pane.title) + '</span>';
      }
      var meta = AGENT_META[pane.agent] || AGENT_META.claude;
      var glyph = STATUS_GLYPH[pane.status] || '\u25cf';
      var badgeHtml = '';
      if (badgeStyle === 'emoji') {
        badgeHtml = '<span class="zpane-badge">' + meta.emoji + '</span>';
      } else if (badgeStyle === 'name') {
        badgeHtml = '<span class="zpane-badge zname">' + escHtml(pane.agent) + '</span>';
      } else if (badgeStyle === 'ascii') {
        badgeHtml = '<span class="zpane-badge">[' + meta.ascii + ']</span>';
      }
      var branchHtml = pane.branch ? '<span class="zpane-branch">[' + escHtml(pane.branch) + ']</span>' : '';
      return badgeHtml +
        '<span class="zpane-glyph">' + glyph + '</span>' +
        '<span class="zpane-title">' + escHtml(pane.title) + '</span>' +
        branchHtml +
        '<span class="zpane-age">' + escHtml(pane.age || '-') + '</span>';
    }

    function makePaneEl(pane, idx, isZoomed) {
      var btn = d.createElement('button');
      btn.type = 'button';
      var isFlashing = (pane.status === 'waiting' || pane.status === 'done') && flashOn;
      var cls = 'zpane';
      if (isFlashing) { cls += ' flashing'; }
      if (idx === focusedIdx) { cls += ' is-focused'; }
      if (isZoomed) { cls += ' zoomed'; }
      btn.className = cls;
      btn.setAttribute('data-agent', pane.agent);
      btn.setAttribute('data-status', pane.status);
      btn.setAttribute('data-pane-idx', String(idx));
      btn.setAttribute('aria-label', pane.agent + ' pane ' + (idx + 1) + ', ' + pane.status + ', ' + pane.title);
      var hintRight = pane.status === 'done' ? 'click to ack \u00b7 right-click /clear' : (isZoomed ? 'click to exit zoom' : 'right-click /clear');
      btn.innerHTML =
        '<div class="zpane-head">' + formatTitle(pane, isFlashing) + '</div>' +
        '<div class="zpane-body">' +
          '<div class="prompt">' + escHtml(pane.prompt) + '</div>' +
          '<div class="detail">' + escHtml(pane.detail) + '</div>' +
          '<div class="state-tag"><span>state: ' + escHtml(pane.status) + '</span><span>' + hintRight + '</span></div>' +
        '</div>';

      btn.addEventListener('mouseenter', function () {
        if (!hoverFocusOn || activePopup || zoomedIdx !== null) { return; }
        if (focusedIdx !== idx) {
          focusedIdx = idx;
          SFX.hoverTick();
          // Hover focuses the pane cleanly — never clears white `done` highlight!
          Array.prototype.forEach.call(gridEl.querySelectorAll('.zpane'), function (el) {
            el.classList.toggle('is-focused', parseInt(el.getAttribute('data-pane-idx'), 10) === idx);
          });
          setCmdText('mog mouse  # hovered pane ' + (idx + 1) + ' (' + pane.title + ') -> focused, white done stays lit');
        }
      });

      btn.addEventListener('click', function () {
        focusedIdx = idx;
        if (zoomedIdx !== null) {
          zoomedIdx = null;
          SFX.popupClose();
          setCmdText('mog zoom  # restored tiled grid');
          renderGrid();
          return;
        }
        if (pane.status === 'done') {
          // Clicking white done pane snaps it back to dark idle cleanly.
          pane.status = 'idle';
          pane.detail = 'acknowledged by click (snapped back to dark)';
          SFX.clickClear();
          setCmdText('click ack -> pane ' + (idx + 1) + ' cleared to native dark');
        } else if (pane.status === 'working') {
          pane.status = 'done';
          pane.age = '1s';
          pane.detail = 'cool white READY until clicked (hover safe)';
          SFX.doneChime();
          setCmdText('turn finished -> unfocused pane ' + (idx + 1) + ' lit cool white');
        } else if (pane.status === 'waiting') {
          pane.status = 'working';
          pane.age = '1s';
          pane.detail = 'approved prompt, resumed turn';
          SFX.tick();
          setCmdText('approved waiting prompt -> pane ' + (idx + 1) + ' working');
        } else {
          pane.status = 'waiting';
          pane.age = '2s';
          if (pane.status === 'waiting' && pane.title === 'new session') { pane.title = 'approve bash'; }
          pane.prompt = '? run pytest -q';
          pane.detail = 'warm white WAIT ! (flashes until answered)';
          SFX.waitingAlert();
          setCmdText('permission prompt -> pane ' + (idx + 1) + ' flashing warm white');
        }
        renderGrid();
      });

      btn.addEventListener('contextmenu', function (e) {
        e.preventDefault();
        focusedIdx = idx;
        pane.status = 'fresh';
        pane.title = 'new session';
        pane.age = '-';
        pane.prompt = '/clear';
        pane.detail = 'right-click /clear -> hollow circle reset';
        SFX.rightClickClear();
        setCmdText('right-click -> mog clear-at sent /clear + Enter to pane ' + (idx + 1));
        renderGrid();
      });

      return btn;
    }

    function renderGrid() {
      gridEl.setAttribute('data-tint', tintOn ? 'on' : 'off');
      var counts = { working: 0, done: 0, waiting: 0, idle: 0, fresh: 0 };
      gridEl.innerHTML = '';

      if (zoomedIdx !== null && panesState[zoomedIdx]) {
        gridEl.className = 'zgrid-frame cols-1';
        var zPane = panesState[zoomedIdx];
        counts[zPane.status] = 1;
        gridEl.appendChild(makePaneEl(zPane, zoomedIdx, true));
      } else {
        var preset = PRESETS[currentLayout];
        var rowGroups = (preset && preset.rows && panesState.length === preset.panes.length)
          ? preset.rows
          : computeRowGroups(panesState.length);

        if (rowGroups.length > 1 || (preset && preset.rows)) {
          gridEl.className = 'zgrid-frame rows-mode';
          var cursor = 0;
          rowGroups.forEach(function (rowCols) {
            var rowEl = d.createElement('div');
            rowEl.className = 'zgrid-row cols-' + Math.min(4, rowCols);
            for (var i = 0; i < rowCols && cursor < panesState.length; i++) {
              var pane = panesState[cursor];
              counts[pane.status] = (counts[pane.status] || 0) + 1;
              rowEl.appendChild(makePaneEl(pane, cursor, false));
              cursor += 1;
            }
            gridEl.appendChild(rowEl);
          });
        } else {
          var singleCols = Math.max(1, Math.min(3, panesState.length));
          gridEl.className = 'zgrid-frame cols-' + singleCols;
          panesState.forEach(function (pane, idx) {
            counts[pane.status] = (counts[pane.status] || 0) + 1;
            gridEl.appendChild(makePaneEl(pane, idx, false));
          });
        }
      }

      if (tabLabelEl) {
        tabLabelEl.textContent = 'Zellij (mogmux) | Tab #1' + (zoomedIdx !== null ? ' [FULLSCREEN]' : '');
      }
      if (compactEl) {
        compactEl.textContent =
          counts.working + ' working | ' +
          counts.waiting + ' waiting | ' +
          counts.done + ' ready | ' +
          counts.idle + ' idle';
      }
    }

    function closePopup(silent) {
      clearTimers(splashTimers);
      if (activePopup && !silent) { SFX.popupClose(); }
      activePopup = null;
      if (overlayEl) {
        overlayEl.hidden = true;
        overlayEl.innerHTML = '';
      }
    }

    function renderInboxPopup() {
      var items = [];
      panesState.forEach(function (p, i) {
        if (p.status === 'waiting' || p.status === 'done' || p.status === 'idle') {
          items.push({ pane: p, idx: i });
        }
      });
      var rowsHtml = '';
      if (!items.length) {
        rowsHtml = '<div class="zfloat-row"><span class="zfloat-row-main">All clear &mdash; no panes waiting or ready.</span></div>';
      } else {
        items.forEach(function (it) {
          var badge = it.pane.status === 'waiting' ? 'WAIT !' : (it.pane.status === 'done' ? 'READY' : 'IDLE');
          rowsHtml +=
            '<div class="zfloat-row" data-inbox-idx="' + it.idx + '">' +
              '<div class="zfloat-row-main">' +
                '<strong>[' + badge + '] #' + (it.idx + 1) + ' ' + escHtml(it.pane.title) + '</strong>' +
                '<div class="zfloat-row-sub">' + escHtml(it.pane.agent) + ' &middot; ' + escHtml(it.pane.prompt) + '</div>' +
              '</div>' +
              '<div class="zfloat-row-btns">' +
                '<button type="button" class="sim-btn" data-inbox-act="y" data-idx="' + it.idx + '">[y]</button>' +
                '<button type="button" class="sim-btn" data-inbox-act="n" data-idx="' + it.idx + '">[n]</button>' +
                '<button type="button" class="sim-btn" data-inbox-act="c" data-idx="' + it.idx + '">[/clear]</button>' +
                '<button type="button" class="sim-btn" data-inbox-act="zoom" data-idx="' + it.idx + '">focus+zoom</button>' +
              '</div>' +
            '</div>';
        });
      }
      overlayEl.innerHTML =
        '<div class="zfloat" role="dialog" aria-label="mog inbox floating popup">' +
          '<div class="zfloat-bar"><span>mog inbox &mdash; Alt+Shift+i</span><button type="button" class="zfloat-close" id="zfloat-x">Esc / close</button></div>' +
          '<div class="zfloat-body">' + rowsHtml + '</div>' +
          '<div class="zfloat-foot">Send y / n / /clear directly from the popup without hunting tabs</div>' +
        '</div>';
      overlayEl.hidden = false;
      d.getElementById('zfloat-x').addEventListener('click', function () { closePopup(); });
      Array.prototype.forEach.call(overlayEl.querySelectorAll('[data-inbox-act]'), function (b) {
        b.addEventListener('click', function () {
          var idx = parseInt(b.getAttribute('data-idx'), 10);
          var act = b.getAttribute('data-inbox-act');
          var p = panesState[idx];
          if (!p) { return; }
          if (act === 'y' || act === 'n') {
            p.status = 'working';
            p.prompt = '> sent "' + act + '" from mog inbox';
            p.detail = 'resumed turn inline';
            SFX.tick();
            renderGrid();
            renderInboxPopup();
          } else if (act === 'c') {
            p.status = 'fresh';
            p.title = 'new session';
            p.age = '-';
            p.prompt = '/clear';
            p.detail = 'cleared from mog inbox';
            SFX.rightClickClear();
            renderGrid();
            renderInboxPopup();
          } else if (act === 'zoom') {
            focusedIdx = idx;
            zoomedIdx = idx;
            if (p.status === 'done') { p.status = 'idle'; }
            SFX.balanceSnap();
            closePopup(true);
            setCmdText('mog inbox -> focus + fullscreen zoom on pane ' + (idx + 1));
            renderGrid();
          }
        });
      });
    }

    function renderTopPopup() {
      var rowsHtml = '';
      panesState.forEach(function (p, i) {
        var mark = i === focusedIdx ? '* ' : '  ';
        rowsHtml +=
          '<div class="zfloat-row">' +
            '<div class="zfloat-row-main">' +
              '<strong>' + mark + (i + 1) + '. [' + escHtml(p.status.toUpperCase()) + '] ' + escHtml(p.title) + '</strong>' +
              '<div class="zfloat-row-sub">' + escHtml(p.agent) + (p.branch ? ' &middot; [' + escHtml(p.branch) + ']' : '') + ' &middot; age ' + escHtml(p.age || '-') + '</div>' +
            '</div>' +
            '<div class="zfloat-row-btns">' +
              '<button type="button" class="sim-btn" data-top-act="focus" data-idx="' + i + '">focus</button>' +
              '<button type="button" class="sim-btn" data-top-act="zoom" data-idx="' + i + '">[z] zoom</button>' +
              '<button type="button" class="sim-btn" data-top-act="clear" data-idx="' + i + '">[c] /clear</button>' +
              '<button type="button" class="sim-btn" data-top-act="close" data-idx="' + i + '">[x] close</button>' +
            '</div>' +
          '</div>';
      });
      overlayEl.innerHTML =
        '<div class="zfloat" role="dialog" aria-label="mog top dashboard popup">' +
          '<div class="zfloat-bar"><span>mog top &mdash; Alt+Shift+t</span><button type="button" class="zfloat-close" id="zfloat-x">Esc / close</button></div>' +
          '<div class="zfloat-body">' + rowsHtml + '</div>' +
          '<div class="zfloat-foot">[Enter] focus  [z] zoom  [p] peek  [c] clear  [x] close  [i] inbox  [b] bal  [q] quit</div>' +
        '</div>';
      overlayEl.hidden = false;
      d.getElementById('zfloat-x').addEventListener('click', function () { closePopup(); });
      Array.prototype.forEach.call(overlayEl.querySelectorAll('[data-top-act]'), function (b) {
        b.addEventListener('click', function () {
          var idx = parseInt(b.getAttribute('data-idx'), 10);
          var act = b.getAttribute('data-top-act');
          var p = panesState[idx];
          if (!p) { return; }
          if (act === 'focus') {
            focusedIdx = idx;
            if (p.status === 'done') { p.status = 'idle'; SFX.clickClear(); } else { SFX.tick(); }
            closePopup(true);
            renderGrid();
          } else if (act === 'zoom') {
            focusedIdx = idx;
            zoomedIdx = idx;
            if (p.status === 'done') { p.status = 'idle'; }
            SFX.balanceSnap();
            closePopup(true);
            renderGrid();
          } else if (act === 'clear') {
            p.status = 'fresh';
            p.title = 'new session';
            p.prompt = '/clear';
            SFX.rightClickClear();
            renderGrid();
            renderTopPopup();
          } else if (act === 'close' && panesState.length > 1) {
            panesState.splice(idx, 1);
            focusedIdx = Math.min(focusedIdx, panesState.length - 1);
            SFX.balanceSnap();
            renderGrid();
            renderTopPopup();
          }
        });
      });
    }

    function renderFocusPopup() {
      var q = focusQuery.trim().toLowerCase();
      var matches = [];
      panesState.forEach(function (p, i) {
        var hay = (p.agent + ' ' + p.title + ' ' + p.branch + ' ' + p.status).toLowerCase();
        if (!q || hay.indexOf(q) !== -1) { matches.push({ pane: p, idx: i }); }
      });
      var rowsHtml = matches.map(function (m) {
        return '<div class="zfloat-row">' +
          '<div class="zfloat-row-main"><strong>#' + (m.idx + 1) + ' ' + escHtml(m.pane.title) + '</strong>' +
          '<div class="zfloat-row-sub">' + escHtml(m.pane.agent) + ' &middot; ' + escHtml(m.pane.status) + '</div></div>' +
          '<div class="zfloat-row-btns">' +
            '<button type="button" class="sim-btn" data-foc-idx="' + m.idx + '" data-foc-zoom="0">jump</button>' +
            '<button type="button" class="sim-btn" data-foc-idx="' + m.idx + '" data-foc-zoom="1">jump + zoom</button>' +
          '</div>' +
        '</div>';
      }).join('') || '<div class="zfloat-row"><span class="zfloat-row-main">No matching panes.</span></div>';

      overlayEl.innerHTML =
        '<div class="zfloat" role="dialog" aria-label="mog focus fuzzy popup">' +
          '<div class="zfloat-bar"><span>mog focus / mog zoom &mdash; Alt+Shift+f</span><button type="button" class="zfloat-close" id="zfloat-x">Esc / close</button></div>' +
          '<div class="zfloat-body">' +
            '<input type="search" class="zfloat-input" id="zfocus-q" placeholder="fuzzy filter by title, agent, branch..." value="' + escHtml(focusQuery) + '">' +
            rowsHtml +
          '</div>' +
        '</div>';
      overlayEl.hidden = false;
      d.getElementById('zfloat-x').addEventListener('click', function () { closePopup(); });
      var inp = d.getElementById('zfocus-q');
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
        inp.addEventListener('input', function () {
          focusQuery = inp.value;
          SFX.tick(3.2, 0.018, 0.09);
          renderFocusPopup();
        });
      }
      Array.prototype.forEach.call(overlayEl.querySelectorAll('[data-foc-idx]'), function (b) {
        b.addEventListener('click', function () {
          var idx = parseInt(b.getAttribute('data-foc-idx'), 10);
          var z = b.getAttribute('data-foc-zoom') === '1';
          focusedIdx = idx;
          zoomedIdx = z ? idx : null;
          if (panesState[idx] && panesState[idx].status === 'done') { panesState[idx].status = 'idle'; }
          SFX.balanceSnap();
          closePopup(true);
          setCmdText(z ? ('mog zoom "' + panesState[idx].title + '"') : ('mog focus "' + panesState[idx].title + '"'));
          renderGrid();
        });
      });
    }

    function openPopup(kind) {
      if (activePopup === kind) { closePopup(); return; }
      closePopup(true);
      activePopup = kind;
      SFX.popupOpen();
      if (kind === 'inbox') { setCmdText('mog inbox  # floating triage popup (Alt+Shift+i)'); renderInboxPopup(); }
      else if (kind === 'top') { setCmdText('mog top  # live floating mission control (Alt+Shift+t)'); renderTopPopup(); }
      else if (kind === 'focus') { focusQuery = ''; setCmdText('mog focus  # fuzzy pane jump + zoom (Alt+Shift+f)'); renderFocusPopup(); }
    }

    var poniesPromise = null;
    function loadPonies() {
      if (window.MOGMUX_PONIES) { return Promise.resolve(window.MOGMUX_PONIES); }
      if (!poniesPromise) {
        poniesPromise = new Promise(function (resolve, reject) {
          var s = d.createElement('script');
          s.src = '/ponies.js';
          s.onload = function () { resolve(window.MOGMUX_PONIES); };
          s.onerror = reject;
          d.head.appendChild(s);
        });
      }
      return poniesPromise;
    }

    function playSplashIntro() {
      clearTimers(splashTimers);
      closePopup(true);
      activePopup = 'splash';
      setCmdText('mog splash  # welcome to mogmux. i love you.');
      SFX.splashIntro();

      overlayEl.innerHTML =
        '<div class="zsplash" id="zsplash-box" title="Click or press Esc to skip">' +
          '<pre class="zpony" id="zsplash-pre" aria-label="A pony says: welcome to mogmux. i love you."></pre>' +
          '<div class="zpony-hint">click or press Esc to enter the grid</div>' +
        '</div>';
      overlayEl.hidden = false;
      d.getElementById('zsplash-box').addEventListener('click', function () { closePopup(); renderGrid(); });

      loadPonies().then(function (data) {
        var preEl = d.getElementById('zsplash-pre');
        if (!preEl || activePopup !== 'splash' || !data) { return; }
        if (!d.getElementById('zpony-css')) {
          var st = d.createElement('style');
          st.id = 'zpony-css';
          st.textContent = data.css;
          d.head.appendChild(st);
        }
        var pony = data.ponies[Math.floor(Math.random() * data.ponies.length)];
        var rows = pony.rows;
        var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        var steps = reduce ? 1 : 14;
        for (var s = 1; s <= steps; s++) {
          (function (step) {
            splashTimers.push(setTimeout(function () {
              if (activePopup !== 'splash') { return; }
              var n = Math.max(1, Math.round(rows.length * step / steps));
              preEl.innerHTML = rows.slice(0, n).join('\n');
            }, step * 45));
          })(s);
        }
      }).catch(function () {
        var preEl = d.getElementById('zsplash-pre');
        if (preEl) { preEl.textContent = 'welcome to mogmux. i love you.'; }
      });

      splashTimers.push(setTimeout(function () {
        if (activePopup === 'splash') { closePopup(true); renderGrid(); setCmdText('mog  # grid ready'); }
      }, 3400));
    }

    function tickFlash() {
      flashOn = !flashOn;
      Array.prototype.forEach.call(gridEl.querySelectorAll('.zpane[data-status="waiting"], .zpane[data-status="done"]'), function (el) {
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
        closePopup(true);
        zoomedIdx = null;
        focusedIdx = 0;
        currentLayout = btn.getAttribute('data-sim-layout');
        panesState = PRESETS[currentLayout].panes.map(function (p) { return Object.assign({}, p); });
        Array.prototype.forEach.call(d.querySelectorAll('[data-sim-layout]'), function (b) {
          b.setAttribute('aria-pressed', b === btn ? 'true' : 'false');
        });
        SFX.balanceSnap();
        setCmdText(PRESETS[currentLayout].cmd);
        renderGrid();
      });
    });

    Array.prototype.forEach.call(d.querySelectorAll('[data-sim-badge]'), function (btn) {
      btn.addEventListener('click', function () {
        SFX.tick();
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
        SFX.tick();
        tintOn = !tintOn;
        tintBtn.setAttribute('aria-pressed', tintOn ? 'true' : 'false');
        tintBtn.textContent = 'tint: ' + (tintOn ? 'on' : 'off');
        renderGrid();
      });
    }

    var hoverBtn = d.getElementById('sim-hover-btn');
    if (hoverBtn) {
      hoverBtn.addEventListener('click', function () {
        SFX.tick();
        hoverFocusOn = !hoverFocusOn;
        hoverBtn.setAttribute('aria-pressed', hoverFocusOn ? 'true' : 'false');
        hoverBtn.textContent = 'hover focus: ' + (hoverFocusOn ? 'on' : 'off');
      });
    }

    var sfxBtn = d.getElementById('sim-sfx-btn');
    if (sfxBtn) {
      sfxBtn.addEventListener('click', function () {
        var next = !SFX.isEnabled();
        SFX.setEnabled(next);
        sfxBtn.setAttribute('aria-pressed', next ? 'true' : 'false');
        sfxBtn.textContent = 'atari sfx: ' + (next ? 'on' : 'off');
        if (next) { SFX.popupOpen(); }
      });
    }

    Array.prototype.forEach.call(d.querySelectorAll('[data-popup]'), function (b) {
      b.addEventListener('click', function () { openPopup(b.getAttribute('data-popup')); });
    });

    var splashBtn = d.getElementById('sim-splash-btn');
    if (splashBtn) { splashBtn.addEventListener('click', playSplashIntro); }

    var nextBtn = d.getElementById('sim-next-btn');
    if (nextBtn) {
      nextBtn.addEventListener('click', function () {
        closePopup(true);
        var order = ['waiting', 'done', 'idle'];
        var picked = -1;
        for (var o = 0; o < order.length && picked === -1; o++) {
          for (var offset = 1; offset <= panesState.length; offset++) {
            var idx = (focusedIdx + offset) % panesState.length;
            if (panesState[idx].status === order[o]) { picked = idx; break; }
          }
        }
        if (picked !== -1) {
          focusedIdx = picked;
          if (panesState[picked].status === 'done') { panesState[picked].status = 'idle'; SFX.clickClear(); }
          else { SFX.waitingAlert(); }
          setCmdText('mog next -> jumped to pane ' + (picked + 1) + ' (' + panesState[picked].title + ')');
          renderGrid();
        }
      });
    }

    var wisprBtn = d.getElementById('sim-wispr-btn');
    if (wisprBtn) {
      wisprBtn.addEventListener('click', function () {
        clearTimers(wisprTimers);
        closePopup(true);
        var sample = WISPR_SAMPLES[wisprCursor % WISPR_SAMPLES.length];
        var targetIdx = focusedIdx < panesState.length ? focusedIdx : 0;
        var target = panesState[targetIdx];
        wisprCursor += 1;
        focusedIdx = targetIdx;
        target.status = 'working';
        target.age = '0s';
        target.prompt = '[Wispr Flow pasted + auto-Enter] ' + sample.prompt;
        target.detail = 'summarizing prompt in background...';
        SFX.wisprDictate();
        setCmdText('mog mouse -> Wispr Flow auto-Enter into hovered pane ' + (targetIdx + 1));
        renderGrid();
        wisprTimers.push(setTimeout(function () {
          target.title = sample.title;
          target.detail = 'worker updated title (~420ms)';
          renderGrid();
        }, 480));
        wisprTimers.push(setTimeout(function () {
          // Focus moved elsewhere -> pane finishes unfocused & lights cool white!
          var other = (targetIdx + 1) % panesState.length;
          focusedIdx = other;
          target.status = 'done';
          target.age = '1s';
          target.detail = 'finished while unfocused -> cool white until clicked';
          SFX.doneChime();
          setCmdText('pane ' + (targetIdx + 1) + ' finished -> cool white READY (click to clear)');
          renderGrid();
        }, 1250));
      });
    }

    var addBtn = d.getElementById('sim-add-btn');
    if (addBtn) {
      addBtn.addEventListener('click', function () {
        closePopup(true);
        if (panesState.length >= 8) { SFX.tick(1.5, 0.04, 0.14); setCmdText('max 8 panes in web preview'); return; }
        nextPaneId += 1;
        var n = nextPaneId;
        panesState.push({
          id: n,
          agent: panesState.length % 3 === 0 ? 'codex' : (panesState.length % 2 === 0 ? 'agy' : 'claude'),
          status: 'fresh',
          title: 'new session',
          branch: 'wt-' + n + '*',
          age: '-',
          prompt: 'git worktree .mogmux-wt/' + n,
          detail: 'mog wt feat-' + n + ' -> auto-balanced'
        });
        SFX.balanceSnap();
        setCmdText('mog wt feat-' + n + '  # added worktree pane + balanced to ' + computeRowGroups(panesState.length).join('+'));
        renderGrid();
      });
    }

    var closeBtn = d.getElementById('sim-close-btn');
    if (closeBtn) {
      closeBtn.addEventListener('click', function () {
        closePopup(true);
        if (panesState.length <= 2) { SFX.tick(1.5, 0.04, 0.14); return; }
        var idx = panesState.findIndex(function (p) { return p.status === 'fresh' || p.status === 'idle'; });
        if (idx === -1) { idx = panesState.length - 1; }
        panesState.splice(idx, 1);
        focusedIdx = Math.min(focusedIdx, panesState.length - 1);
        zoomedIdx = null;
        SFX.balanceSnap();
        setCmdText('mog close --fresh  # closed pane & rebalanced -> ' + computeRowGroups(panesState.length).join('+'));
        renderGrid();
      });
    }

    var balBtn = d.getElementById('sim-balance-btn');
    if (balBtn) {
      balBtn.addEventListener('click', function () {
        closePopup(true);
        zoomedIdx = null;
        SFX.balanceSnap();
        setCmdText('mog balance -> ' + panesState.length + ' panes snapped to ' + computeRowGroups(panesState.length).join(' + '));
        renderGrid();
      });
    }

    d.addEventListener('keydown', function (e) {
      var tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : '';
      if (tag === 'input' || tag === 'textarea') {
        if (e.key === 'Escape') { closePopup(); }
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) { return; }
      var simBox = d.querySelector('.sim');
      if (simBox && simBox.getAttribute('data-mode') === 'story') { return; }
      if (e.key === 'Escape') {
        if (activePopup) { closePopup(); }
        else if (zoomedIdx !== null) { zoomedIdx = null; SFX.popupClose(); renderGrid(); }
        return;
      }
      if (e.key === 't') { openPopup('top'); }
      else if (e.key === 'i') { openPopup('inbox'); }
      else if (e.key === 'f') { openPopup('focus'); }
      else if (e.key === 'n' && nextBtn) { nextBtn.click(); }
      else if (e.key === 's') { playSplashIntro(); }
    });

    /* ---------- guided walkthrough (default view) ---------- */
    var simEl = d.querySelector('.sim');
    var storyTextEl = d.getElementById('story-text');
    var storyStepEl = d.getElementById('story-step');
    var storyPlayBtn = d.getElementById('story-play');
    var storyPrevBtn = d.getElementById('story-prev');
    var storyNextBtn = d.getElementById('story-next');
    var storyFreeBtn = d.getElementById('story-free');
    var storyBackBtn = d.getElementById('story-back');
    var reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    var STORY_PANES = [
      { id: 0, agent: 'claude', status: 'working', title: 'stripe webhook fix', branch: '', age: '42s', prompt: '> retry on duplicate events', detail: 'editing webhooks.py' },
      { id: 1, agent: 'claude', status: 'working', title: 'oauth token cache', branch: '', age: '1m', prompt: '> running the test suite', detail: '9 of 14 tests passed' },
      { id: 2, agent: 'codex', status: 'working', title: 'slow query audit', branch: '', age: '3m', prompt: '> EXPLAIN ANALYZE orders', detail: 'reading query plans' },
      { id: 3, agent: 'codex', status: 'working', title: 'signup form copy', branch: '', age: '2m', prompt: '> rewriting error messages', detail: 'editing SignupForm.tsx' },
      { id: 4, agent: 'claude', status: 'working', title: 'flaky ci test', branch: '', age: '18s', prompt: '> reading ci logs', detail: 'test_payments times out' },
      { id: 5, agent: 'agy', status: 'working', title: 'docs for v2 api', branch: '', age: '4m', prompt: '> writing endpoint docs', detail: 'docs/api/v2.md' }
    ];
    function setPane(i, fields) { panesState[i] = Object.assign({}, panesState[i], fields); }
    var STORY = [
      { text: 'Six AI coding agents, one terminal window. Each pane is titled with what that agent is doing, written for you.', cmd: 'mog',
        apply: function () { panesState = STORY_PANES.map(function (p) { return Object.assign({}, p); }); focusedIdx = 3; } },
      { text: 'An agent finishes. Its pane turns light, so you notice even while you work somewhere else.', cmd: 'mog',
        apply: function () { setPane(1, { status: 'done', prompt: '> all 14 tests passed', detail: 'finished in 3m' }); } },
      { text: 'Another agent wants your OK before it runs a command. Its pane flashes until you answer.', cmd: 'mog',
        apply: function () { setPane(4, { status: 'waiting', prompt: '? run pytest -q  [y/n]', detail: 'waiting for you' }); } },
      { text: 'Type mog next and you land on the agent that is waiting. No hunting through tabs.', cmd: 'mog next',
        apply: function () { focusedIdx = 4; } },
      { text: 'Answer it and it goes back to work. The finished pane stays light until you click it.', cmd: 'y',
        apply: function () { setPane(4, { status: 'working', prompt: '> running pytest -q', detail: 'fix confirmed, 31 passed' }); } }
    ];
    var storyIdx = 0;
    var storyTimer = null;
    var storyPlaying = false;
    var STORY_MS = 4200;

    function showStory(i) {
      storyIdx = i;
      if (storyTextEl) { storyTextEl.textContent = STORY[i].text; }
      if (storyStepEl) { storyStepEl.textContent = (i + 1) + ' of ' + STORY.length; }
      setCmdText(STORY[i].cmd);
      renderGrid();
    }
    function goStory(i) {
      // replay from the start so every step shows the right state
      var target = (i + STORY.length) % STORY.length;
      for (var k = 0; k <= target; k++) { STORY[k].apply(); }
      showStory(target);
    }
    function schedule() {
      clearTimeout(storyTimer);
      if (storyPlaying) { storyTimer = setTimeout(function () { goStory(storyIdx + 1); schedule(); }, STORY_MS); }
    }
    function setPlaying(on) {
      storyPlaying = on;
      if (storyPlayBtn) { storyPlayBtn.textContent = on ? 'pause' : 'play'; storyPlayBtn.setAttribute('aria-pressed', on ? 'true' : 'false'); }
      schedule();
    }
    function enterStory() {
      if (simEl) { simEl.setAttribute('data-mode', 'story'); }
      badgeStyle = 'name';
      closePopup(true);
      zoomedIdx = null;
      currentLayout = '3x2';
      goStory(0);
      setPlaying(!reduceMotion);
    }
    function enterFree() {
      setPlaying(false);
      if (simEl) { simEl.setAttribute('data-mode', 'free'); }
      badgeStyle = 'emoji';
      Array.prototype.forEach.call(d.querySelectorAll('[data-sim-badge]'), function (b) {
        b.setAttribute('aria-pressed', b.getAttribute('data-sim-badge') === 'emoji' ? 'true' : 'false');
      });
      panesState = PRESETS['3x2'].panes.map(function (p) { return Object.assign({}, p); });
      focusedIdx = 0;
      setCmdText(PRESETS['3x2'].cmd);
      renderGrid();
    }
    if (storyPlayBtn) { storyPlayBtn.addEventListener('click', function () { setPlaying(!storyPlaying); }); }
    if (storyPrevBtn) { storyPrevBtn.addEventListener('click', function () { setPlaying(false); goStory(storyIdx - 1); }); }
    if (storyNextBtn) { storyNextBtn.addEventListener('click', function () { setPlaying(false); goStory(storyIdx + 1); }); }
    if (storyFreeBtn) { storyFreeBtn.addEventListener('click', enterFree); }
    if (storyBackBtn) { storyBackBtn.addEventListener('click', enterStory); }
    // touching the grid during the walkthrough pauses it instead of fighting the user
    gridEl.addEventListener('pointerdown', function () {
      if (simEl && simEl.getAttribute('data-mode') === 'story') { setPlaying(false); }
    }, true);
    if ('IntersectionObserver' in window && simEl) {
      var wasPlaying = false;
      new IntersectionObserver(function (entries) {
        if (!simEl || simEl.getAttribute('data-mode') !== 'story') { return; }
        if (!entries[0].isIntersecting && storyPlaying) { wasPlaying = true; setPlaying(false); }
        else if (entries[0].isIntersecting && wasPlaying) { wasPlaying = false; setPlaying(true); }
      }).observe(simEl);
    }

    if (simEl && simEl.getAttribute('data-start') === 'free') { enterFree(); } else { enterStory(); }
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

  /* ---------- hero install copy ---------- */
  Array.prototype.forEach.call(d.querySelectorAll('[data-copy]'), function (btn) {
    btn.addEventListener('click', function () {
      var src = d.getElementById(btn.getAttribute('data-copy'));
      if (!src || !navigator.clipboard) { return; }
      navigator.clipboard.writeText(src.textContent).then(function () {
        btn.textContent = 'copied';
        btn.classList.add('done');
        setTimeout(function () { btn.textContent = 'copy'; btn.classList.remove('done'); }, 1400);
      });
    });
  });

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

  // Phone: start the sideways-scrolling capture centered on the lit panes.
  var shotFrame = d.querySelector('.shot-frame, .fig-frame');
  if (shotFrame && shotFrame.scrollWidth > shotFrame.clientWidth) {
    shotFrame.scrollLeft = (shotFrame.scrollWidth - shotFrame.clientWidth) / 2;
  }
})();
