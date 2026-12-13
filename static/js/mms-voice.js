/* ==========================================================================
   MMS — voice recorder
   --------------------------------------------------------------------------
   One recorder for the whole application.

   There used to be two: the block on the issue and purchase-request
   forms, and a second one inside the work-order part request panel.
   They had drifted apart — and the drift is what broke voice notes in
   production: one of them labelled the recording with the recorder's
   full MIME ("audio/webm;codecs=opus"), which the server's allow-list
   refused, so every recording failed to upload.

   This module owns the mechanics (pick a format, record, label the
   file, upload, report the result). A page tells it where its buttons
   are and where the recording should go.
   ========================================================================== */
(function () {
  "use strict";

  var MIME_PREFERENCE = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4;codecs=mp4a.40.2",
    "audio/mp4",
    "audio/ogg;codecs=opus",
    "audio/ogg",
  ];

  function pickMime() {
    if (typeof MediaRecorder === "undefined" || !MediaRecorder.isTypeSupported) {
      return "";
    }
    for (var i = 0; i < MIME_PREFERENCE.length; i++) {
      try {
        if (MediaRecorder.isTypeSupported(MIME_PREFERENCE[i])) return MIME_PREFERENCE[i];
      } catch (e) {
        /* an unsupported candidate is not an error */
      }
    }
    return "";
  }

  /* The Blob type has to be the bare type: a parameterised type is
     refused by the server and confuses the player's decoder. When the
     recorder was built without an explicit type some browsers report
     an empty string — fall back to the type of the first chunk. */
  function bareType(recorder, chunks) {
    var raw =
      (recorder && recorder.mimeType) ||
      (chunks && chunks[0] && chunks[0].type) ||
      "audio/webm";
    return String(raw).split(";")[0].trim().toLowerCase();
  }

  function extensionFor(mime) {
    if (mime.indexOf("mp4") >= 0 || mime.indexOf("m4a") >= 0) return "m4a";
    if (mime.indexOf("ogg") >= 0) return "ogg";
    if (mime.indexOf("wav") >= 0) return "wav";
    if (mime.indexOf("mpeg") >= 0) return "mp3";
    return "webm";
  }

  function formatSeconds(seconds) {
    var m = Math.floor(seconds / 60);
    var s = String(seconds % 60);
    if (s.length < 2) s = "0" + s;
    return m + ":" + s;
  }

  function csrfToken() {
    var el = document.querySelector("[name=csrfmiddlewaretoken]");
    return el ? el.value : "";
  }

  /**
   * mount(options) — wire one recorder to the page.
   *
   * options:
   *   root            the panel the recorder lives in — every lookup is
   *                     scoped to it (two recorders share the page)
   *   start, stop, timer, status, preview, discard, hidden   selectors
   *   previewBox    the element shown/hidden around the preview
   *   section       the panel the recorder lives in (state classes)
   *   stateClass    the prefix of the state classes (e.g. "mms-voice-")
   *   uploadUrl        where the recording is posted
   *   fields           extra form fields (entity_type, entity_id, …)
   *   filenamePrefix   name prefix for the uploaded file
   *   maxSeconds       auto-stop (default 60)
   *   i18n             the translation bundle (T)
   *   mode             "disabled" (both buttons stay visible, the
   *                     unusable one is disabled) or "display" (one
   *                     button at a time)
   *   pending          true → the recording is uploaded to
   *                     /attachments/upload-pending/ and only its id is
   *                     kept; false → it is uploaded straight to the
   *                     entity
   */
  function mount(options) {
    var cfg = options || {};
    var T = cfg.i18n || {};

    /* The work order page carries two recorders (one for the work order
       itself, one inside the part request panel) and they used the same
       element ids — so both recorders bound to the same buttons and one
       click recorded twice. Every lookup is therefore scoped to the
       panel the recorder lives in. */
    var root = cfg.root ? document.querySelector(cfg.root) : document;
    // The panel is not on every page (the work order page only shows it
    // when the work order has a part request form) — no panel, no recorder.
    if (!root) return null;

    function el(sel) {
      if (!sel) return null;
      return root.querySelector(sel);
    }

    var startBtn = el(cfg.start);
    var stopBtn = el(cfg.stop);
    if (!startBtn || !stopBtn) return null;

    var timerEl = el(cfg.timer);
    var statusEl = el(cfg.status);
    var previewEl = el(cfg.preview);
    var previewBox = el(cfg.previewBox) || previewEl;
    var discardBtn = el(cfg.discard);
    var hiddenEl = el(cfg.hidden);

    var mediaRecorder = null;
    var chunks = [];
    var stream = null;
    var timer = null;
    var startedAt = 0;
    var maxSeconds = cfg.maxSeconds || 60;

    function setStatus(text, tone) {
      if (!statusEl) return;
      statusEl.textContent = text;
      statusEl.style.color = tone === "error" ? "#dc3545" : tone === "ok" ? "#16a34a" : "";
      statusEl.style.fontWeight = tone ? "700" : "";
    }

    /* Two ways of showing what is available: the issue form keeps both
       buttons on screen and disables the one that cannot be used, the
       work order panel shows one button at a time. */
    var mode = cfg.mode || "display";

    function show(el, visible) {
      if (!el) return;
      if (mode === "disabled") {
        el.disabled = !visible;
      } else {
        el.style.display = visible ? "" : "none";
      }
    }

    function stopTracks() {
      if (stream) {
        stream.getTracks().forEach(function (t) {
          try {
            t.stop();
          } catch (e) {
            /* already stopped */
          }
        });
        stream = null;
      }
    }

    /* The state of the recorder is also a class on the panel, so the
       stylesheet can show the recording state (the pulsing dot). */
    var sectionEl = el(cfg.section);
    var statePrefix = cfg.stateClass || "";

    function setState(state) {
      if (!sectionEl || !statePrefix) return;
      sectionEl.classList.remove(
        statePrefix + "recording",
        statePrefix + "uploaded",
        statePrefix + "error"
      );
      if (state) sectionEl.classList.add(statePrefix + state);
    }

    function stop() {
      if (timer) {
        clearInterval(timer);
        timer = null;
      }
      if (mediaRecorder && mediaRecorder.state === "recording") {
        try {
          mediaRecorder.stop();
        } catch (e) {
          /* already stopping */
        }
      }
      show(stopBtn, false);
      show(startBtn, true);
    }

    function upload(file) {
      var form = new FormData();
      form.append("file", file);
      var fields = cfg.fields || {};
      for (var key in fields) {
        if (Object.prototype.hasOwnProperty.call(fields, key)) {
          form.append(key, fields[key]);
        }
      }
      var headers = {};
      var token = csrfToken();
      if (token) headers["X-CSRFToken"] = token;

      setStatus(T.voice_uploading || "Uploading…", null);

      return fetch(cfg.uploadUrl, { method: "POST", body: form, headers: headers })
        .then(function (response) {
          return response
            .json()
            .catch(function () {
              return {};
            })
            .then(function (data) {
              return { ok: response.ok, data: data };
            });
        })
        .then(function (result) {
          if (result.ok && result.data && result.data.id) {
            if (hiddenEl) hiddenEl.value = result.data.id;
            if (previewEl && result.data.url) previewEl.src = result.data.url;
            show(previewBox, true);
            show(discardBtn, true);
            setState("uploaded");
            setStatus(T.voice_attached || "Voice note attached", "ok");
          } else {
            var reason =
              (result.data && result.data.error) ||
              T.voice_unknown_error ||
              "unknown";
            setState("error");
            setStatus(
              (T.voice_upload_failed || "Upload failed: ") + reason,
              "error"
            );
          }
          return result;
        })
        .catch(function (err) {
          setStatus(
            (T.voice_upload_failed || "Upload failed: ") + (err && err.message ? err.message : ""),
            "error"
          );
        });
    }

    function onRecorded() {
      var mime = bareType(mediaRecorder, chunks);
      var blob = new Blob(chunks, { type: mime });
      var file = new File(
        [blob],
        (cfg.filenamePrefix || "voice-") + Date.now() + "." + extensionFor(mime),
        { type: mime }
      );
      if (previewEl) {
        previewEl.src = URL.createObjectURL(blob);
      }
      show(previewBox, true);
      show(discardBtn, true);
      upload(file);
    }

    async function start() {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        var mime = pickMime();
        mediaRecorder = mime
          ? new MediaRecorder(stream, { mimeType: mime })
          : new MediaRecorder(stream);
        chunks = [];
        mediaRecorder.ondataavailable = function (e) {
          if (e.data && e.data.size) chunks.push(e.data);
        };
        mediaRecorder.onstop = onRecorded;
        mediaRecorder.start();
        startedAt = Date.now();
        show(startBtn, false);
        show(stopBtn, true);
        setState("recording");
        setStatus(T.voice_recording || "Recording…", "error");
        timer = setInterval(function () {
          var seconds = Math.floor((Date.now() - startedAt) / 1000);
          if (timerEl) timerEl.textContent = formatSeconds(seconds);
          if (seconds >= maxSeconds) stop();
        }, 250);
      } catch (e) {
        setState("error");
        setStatus(
          T.voice_mic_denied || "Microphone access denied or unavailable.",
          "error"
        );
        show(startBtn, true);
        show(stopBtn, false);
      }
    }

    function discard() {
      stop();
      stopTracks();
      mediaRecorder = null;
      chunks = [];
      if (previewEl) {
        previewEl.removeAttribute("src");
      }
      show(previewBox, false);
      show(discardBtn, false);
      if (hiddenEl) hiddenEl.value = "";
      setState(null);
    }

    /* initial state: the stop button is not available yet */
    if (mode === "display") {
      show(stopBtn, false);
    }
    setState(null);

    startBtn.addEventListener("click", start);
    stopBtn.addEventListener("click", stop);
    if (discardBtn) discardBtn.addEventListener("click", discard);

    return { start: start, stop: stop, discard: discard };
  }

  window.MmsVoice = { mount: mount, pickMime: pickMime, bareType: bareType };
})();
