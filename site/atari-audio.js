/* Real-time Atari SF2 Web Audio engine using trimmed loop-sliced samples from Atari_SF2.sf2. */
(function (global) {
  'use strict';

  var BASE_HZ = {
    sq: 261.65,     // 06_Sq2L.wav (C4 -4c measured)
    bass1: 65.42,   // 01_Bass1L.wav (C2 measured)
    bass4: 33.77,   // 04_Bass4L.wav (C1 +55c measured)
    wierd1: 65.51   // 07_Wierd1L.wav (C2 +2.6c measured)
  };

  var SAMPLE_URLS = {
    drum: 'sfx/drum.wav',
    sq: 'sfx/sq.wav',
    bass1: 'sfx/bass1.wav',
    bass4: 'sfx/bass4.wav',
    noise: 'sfx/noise.wav',
    wierd1: 'sfx/wierd1.wav'
  };

  var ctx = null;
  var master = null;
  var buffers = {};
  var loadingPromise = null;
  var enabled = true;
  var lastHoverMs = 0;

  function ensureContext() {
    if (!enabled) { return null; }
    if (!ctx) {
      var AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) { return null; }
      ctx = new AC();
      master = ctx.createGain();
      master.gain.value = 0.72;
      master.connect(ctx.destination);
    }
    if (ctx.state === 'suspended') {
      ctx.resume().catch(function () {});
    }
    return ctx;
  }

  function loadAll() {
    var c = ensureContext();
    if (!c) { return Promise.resolve(false); }
    if (loadingPromise) { return loadingPromise; }

    var keys = Object.keys(SAMPLE_URLS);
    loadingPromise = Promise.all(keys.map(function (k) {
      return fetch(SAMPLE_URLS[k])
        .then(function (r) {
          if (!r.ok) { throw new Error('HTTP ' + r.status); }
          return r.arrayBuffer();
        })
        .then(function (arr) { return c.decodeAudioData(arr); })
        .then(function (buf) { buffers[k] = buf; })
        .catch(function () {});
    })).then(function () { return true; });
    return loadingPromise;
  }

  function playSample(key, opts) {
    if (!enabled) { return; }
    var c = ensureContext();
    if (!c) { return; }
    var buf = buffers[key];
    if (!buf) {
      loadAll();
      return;
    }

    var when = Math.max(c.currentTime, opts.when || c.currentTime);
    var dur = Math.max(0.015, opts.dur || buf.duration);
    var rate = Math.max(0.08, opts.rate || 1.0);
    var gainVal = Math.max(0.001, Math.min(1.0, opts.gain || 0.25));
    var atk = Math.min(opts.atk || 0.002, dur * 0.3);
    var rel = Math.min(opts.rel || 0.012, dur * 0.5);

    var src = c.createBufferSource();
    src.buffer = buf;
    src.loop = Boolean(opts.loop);
    // Step playbackRate discreetly per Atari 2600 TIA register behavior (no glides).
    src.playbackRate.setValueAtTime(rate, when);
    if (opts.steps && opts.steps.length) {
      for (var i = 0; i < opts.steps.length; i++) {
        var step = opts.steps[i];
        src.playbackRate.setValueAtTime(step.rate, when + step.at);
      }
    }

    var env = c.createGain();
    env.gain.setValueAtTime(0.0001, when);
    env.gain.linearRampToValueAtTime(gainVal, when + atk);
    env.gain.setValueAtTime(gainVal, Math.max(when + atk, when + dur - rel));
    env.gain.exponentialRampToValueAtTime(0.0001, when + dur);

    src.connect(env);
    env.connect(master);
    src.start(when);
    src.stop(when + dur + 0.01);
  }

  function pitchRate(key, targetHz) {
    var base = BASE_HZ[key] || 261.65;
    return targetHz / base;
  }

  var AtariSFX = {
    unlock: function () {
      return loadAll();
    },
    isEnabled: function () {
      return enabled;
    },
    setEnabled: function (val) {
      enabled = Boolean(val);
      if (enabled) { loadAll(); }
      return enabled;
    },

    // Crisp mechanical UI relay tick from 12_d-1R.wav (per AGENTS.md Field Notes)
    tick: function (rate, dur, gain) {
      if (!enabled) { return; }
      playSample('drum', {
        rate: rate || 2.85,
        dur: dur || 0.026,
        gain: gain || 0.18,
        atk: 0.001,
        rel: 0.01
      });
    },

    hoverTick: function () {
      if (!enabled) { return; }
      var nowMs = Date.now();
      if (nowMs - lastHoverMs < 45) { return; }
      lastHoverMs = nowMs;
      playSample('drum', {
        rate: 3.1,
        dur: 0.022,
        gain: 0.1,
        atk: 0.001,
        rel: 0.009
      });
    },

    // Left-click white done pane -> snaps back to dark
    clickClear: function () {
      if (!enabled) { return; }
      var t = ensureContext() ? ctx.currentTime : 0;
      playSample('drum', { when: t, rate: 1.6, dur: 0.035, gain: 0.2, atk: 0.001, rel: 0.012 });
      playSample('sq', { when: t + 0.012, rate: pitchRate('sq', 523.25), dur: 0.048, gain: 0.14, loop: true });
    },

    // Unfocused turn finished -> cool light white READY cue
    doneChime: function () {
      if (!enabled) { return; }
      var c = ensureContext();
      if (!c) { return; }
      var t = c.currentTime;
      var notes = [523.25, 659.25, 783.99]; // C5 - E5 - G5
      for (var i = 0; i < notes.length; i++) {
        playSample('sq', {
          when: t + i * 0.055,
          rate: pitchRate('sq', notes[i]),
          dur: i === notes.length - 1 ? 0.095 : 0.05,
          gain: 0.14,
          loop: true
        });
      }
    },

    // Waiting permission/question -> warm white WAIT alert
    waitingAlert: function () {
      if (!enabled) { return; }
      var c = ensureContext();
      if (!c) { return; }
      var t = c.currentTime;
      playSample('wierd1', { when: t, rate: pitchRate('wierd1', 73.42), dur: 0.14, gain: 0.2, loop: true });
      playSample('sq', { when: t, rate: pitchRate('sq', 440.0), dur: 0.055, gain: 0.16, loop: true });
      playSample('sq', { when: t + 0.065, rate: pitchRate('sq', 349.23), dur: 0.055, gain: 0.15, loop: true });
      playSample('sq', { when: t + 0.13, rate: pitchRate('sq', 440.0), dur: 0.085, gain: 0.16, loop: true });
    },

    // Right-click /clear -> hollow circle new session
    rightClickClear: function () {
      if (!enabled) { return; }
      var c = ensureContext();
      if (!c) { return; }
      var t = c.currentTime;
      playSample('noise', {
        when: t,
        rate: 1.8,
        dur: 0.13,
        gain: 0.17,
        loop: true,
        steps: [
          { at: 0.032, rate: 1.35 },
          { at: 0.064, rate: 0.95 },
          { at: 0.096, rate: 0.65 }
        ]
      });
      playSample('sq', { when: t + 0.075, rate: pitchRate('sq', 523.25), dur: 0.06, gain: 0.12, loop: true });
    },

    // Grid balance / add / close snap
    balanceSnap: function () {
      if (!enabled) { return; }
      var c = ensureContext();
      if (!c) { return; }
      var t = c.currentTime;
      playSample('drum', {
        when: t,
        rate: 0.34,
        dur: 0.13,
        gain: 0.32,
        atk: 0.002,
        rel: 0.025,
        steps: [
          { at: 0.035, rate: 0.22 },
          { at: 0.075, rate: 0.14 }
        ]
      });
      playSample('bass1', { when: t, rate: pitchRate('bass1', 65.42), dur: 0.055, gain: 0.18, loop: true });
      playSample('bass1', { when: t + 0.06, rate: pitchRate('bass1', 98.0), dur: 0.08, gain: 0.18, loop: true });
    },

    popupOpen: function () {
      if (!enabled) { return; }
      var c = ensureContext();
      if (!c) { return; }
      var t = c.currentTime;
      playSample('drum', { when: t, rate: 2.9, dur: 0.024, gain: 0.14, atk: 0.001, rel: 0.008 });
      playSample('sq', { when: t, rate: pitchRate('sq', 392.0), dur: 0.04, gain: 0.12, loop: true });
      playSample('sq', { when: t + 0.045, rate: pitchRate('sq', 587.33), dur: 0.065, gain: 0.13, loop: true });
    },

    popupClose: function () {
      if (!enabled) { return; }
      var c = ensureContext();
      if (!c) { return; }
      var t = c.currentTime;
      playSample('sq', { when: t, rate: pitchRate('sq', 587.33), dur: 0.035, gain: 0.1, loop: true });
      playSample('sq', { when: t + 0.038, rate: pitchRate('sq', 392.0), dur: 0.05, gain: 0.1, loop: true });
    },

    wisprDictate: function () {
      if (!enabled) { return; }
      var c = ensureContext();
      if (!c) { return; }
      var t = c.currentTime;
      var notes = [587.33, 739.99, 880.0]; // D5 -> F#5 -> A5
      for (var i = 0; i < notes.length; i++) {
        playSample('sq', {
          when: t + i * 0.045,
          rate: pitchRate('sq', notes[i]),
          dur: 0.04,
          gain: 0.12,
          loop: true
        });
      }
      playSample('drum', { when: t + 0.17, rate: 1.05, dur: 0.06, gain: 0.24, atk: 0.001, rel: 0.015 });
    },

    // Full ~1.55s Gigachad intro boot score per AGENTS.md Field Notes:
    // stepped 05_Noise1L riser + 01_Bass1L 16ths -> 80ms dead-air slam -> kick + 07_Wierd1L D2 + 04_Bass4L D1 + stepped 06_Sq2L arp
    splashIntro: function () {
      if (!enabled) { return; }
      var c = ensureContext();
      if (!c) { return; }
      loadAll().then(function () {
        if (!enabled || !buffers.drum) { return; }
        var t0 = c.currentTime + 0.02;
        // 1. 8 abrupt stepped noise riser steps over pulsing bass1 16ths (0.00s .. 0.64s)
        var noiseSteps = [];
        for (var i = 1; i < 8; i++) {
          noiseSteps.push({
            at: i * 0.08,
            rate: 0.72 * Math.pow(2, (i * 200) / 1200) // +200c steps up +1400c
          });
        }
        playSample('noise', {
          when: t0,
          rate: 0.72,
          dur: 0.64,
          gain: 0.15,
          loop: true,
          steps: noiseSteps
        });
        for (var b = 0; b < 4; b++) {
          playSample('bass1', {
            when: t0 + b * 0.16,
            rate: pitchRate('bass1', b % 2 === 0 ? 73.42 : 110.0), // D2 / A2
            dur: 0.095,
            gain: 0.2,
            loop: true
          });
        }

        // 2. 80ms dead air (0.64s .. 0.72s) -> massive Atari drop at +0.72s
        var drop = t0 + 0.72;
        playSample('drum', {
          when: drop,
          rate: 0.34,
          dur: 0.15,
          gain: 0.38,
          atk: 0.002,
          rel: 0.03,
          steps: [
            { at: 0.04, rate: 0.22 },
            { at: 0.085, rate: 0.13 }
          ]
        });
        playSample('wierd1', {
          when: drop,
          rate: pitchRate('wierd1', 73.42), // D2 stab
          dur: 0.42,
          gain: 0.2,
          loop: true
        });
        playSample('bass4', {
          when: drop,
          rate: pitchRate('bass4', 36.71), // D1 sub bed
          dur: 0.68,
          gain: 0.26,
          loop: true
        });

        // 3. Stepped 4-note 06_Sq2L arpeggio (70ms spacing) + final octave chime
        var arp = [293.66, 369.99, 440.0, 587.33, 880.0]; // D4 F#4 A4 D5 A5
        for (var n = 0; n < arp.length; n++) {
          playSample('sq', {
            when: drop + n * 0.07,
            rate: pitchRate('sq', arp[n]),
            dur: n === arp.length - 1 ? 0.34 : 0.065,
            gain: n === arp.length - 1 ? 0.18 : 0.15,
            loop: true
          });
        }
        // Crisp drum ticks under closing cadence
        playSample('drum', { when: drop + 0.14, rate: 2.7, dur: 0.032, gain: 0.13, atk: 0.001, rel: 0.01 });
        playSample('drum', { when: drop + 0.28, rate: 2.7, dur: 0.032, gain: 0.13, atk: 0.001, rel: 0.01 });
      });
    }
  };

  // Pre-unlock cleanly on the user's first pointer/key interaction.
  if (typeof global.document !== 'undefined') {
    var armed = false;
    var armOnce = function () {
      if (armed) { return; }
      armed = true;
      loadAll();
    };
    global.document.addEventListener('pointerdown', armOnce, { once: true, passive: true });
    global.document.addEventListener('keydown', armOnce, { once: true, passive: true });
  }

  global.AtariSFX = AtariSFX;
})(window);
