/* ==========================================================================
   MMS — attachment manager
   --------------------------------------------------------------------------
   One implementation for every place that shows attachments. There used
   to be five near-identical copies (the reusable partial, the spare part
   page, the purchase request / order / goods receipt pages, the part
   adjustment page and the work order / repair officer pages). They had
   drifted apart — the spare part copy even hid its functions inside a
   closure, so its upload button did nothing at all.

   The module keeps every endpoint and every permission exactly as they
   were:

     GET  /attachments/<type>/<id>/          list
     POST /attachments/upload/                 upload
     POST /attachments/<id>/set-primary/      set the primary image
     POST /attachments/<id>/delete/           delete

   and it renders the same markup the pages used before (the
   `.attachment-item` element, the thumbnail, the filename, the actions).

   Usage:

     MmsAttachments.mount({
       root: '#attachment-list-work_order-12',
       entityType: 'work_order',
       entityId: 12,
       editable: true,          // show the upload / delete actions
       canDelete: true,         // the viewer may delete (owner or admin)
       withPrimary: true,       // the "set as primary" checkbox
       withCategory: true,      // the category select
       withNote: true,          // the note field
       uploadUrl: '/attachments/upload/',
     });

   The upload controls stay in the template (so they keep their ids and
   their styling); the module only wires them up and draws the list.
   ========================================================================== */
(function () {
  "use strict";

  var UPLOAD_URL = "/attachments/upload/";

  function csrfToken() {
    var el = document.querySelector("[name=csrfmiddlewaretoken]");
    if (el && el.value) return el.value;
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function escapeHtml(value) {
    if (value == null) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatFileSize(bytes) {
    if (typeof bytes !== "number") return "";
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  }

  function formatDate(value) {
    if (!value) return "";
    try {
      return new Date(value).toLocaleString();
    } catch (e) {
      return String(value);
    }
  }

  /* The media block: a thumbnail for an image, a player for a video, a
     link for a PDF and a file glyph for anything else. */
  function mediaHtml(att) {
    var mime = (att.mime_type || "").toLowerCase();
    var fileUrl = att.url || "";
    var thumbUrl = att.thumbnail_url || fileUrl;
    var filename = escapeHtml(att.filename || "file");

    if (mime.indexOf("image/") === 0) {
      return (
        '<a href="' + escapeHtml(fileUrl) + '" target="_blank" rel="noopener" ' +
        'class="mms-attachment-thumb">' +
        '<img src="' + escapeHtml(thumbUrl || fileUrl) + '" alt="' + filename + '">' +
        "</a>"
      );
    }
    if (mime === "video/mp4" || mime === "video/quicktime") {
      return (
        '<video src="' + escapeHtml(fileUrl) + '" controls class="mms-attachment-video"></video>'
      );
    }
    if (mime === "application/pdf") {
      return (
        '<a href="' + escapeHtml(fileUrl) + '" target="_blank" rel="noopener" ' +
        'class="mms-attachment-file">PDF</a>'
      );
    }
    var ext = (att.filename || "").split(".").pop().toUpperCase();
    return (
      '<span class="mms-attachment-file mms-attachment-file--plain">' +
      escapeHtml(ext) +
      "</span>"
    );
  }

  function renderAttachment(att, opts) {
    var filename = escapeHtml(att.filename || "file");
    var uploader = escapeHtml(att.uploaded_by || "");
    var note = escapeHtml(att.note || "");
    var category = escapeHtml(att.category || "PRODUCT");
    var size = formatFileSize(att.size);
    var when = formatDate(att.uploaded_at);

    var meta =
      (att.is_primary ? '<span class="mms-attachment-primary">★</span>' : "") +
      escapeHtml(category) +
      (size ? " · " + escapeHtml(size) : "") +
      (uploader ? " · " + uploader : "") +
      (when ? " · " + escapeHtml(when) : "");

    var actions = "";
    if (opts.editable) {
      if (opts.withSetPrimary && !att.is_primary) {
        actions +=
          '<button type="button" class="mms-btn mms-btn--ghost mms-btn--sm" ' +
          'data-mms-action="set-primary" data-att-id="' + att.id + '">' +
          escapeHtml(opts.i18n.set_primary || "Set as primary") +
          "</button>";
      }
      if (opts.canDelete) {
        actions +=
          '<button type="button" class="mms-btn mms-btn--ghost mms-btn--sm mms-btn--danger-ghost" ' +
          'data-mms-action="delete" data-att-id="' + att.id + '">' +
          escapeHtml(opts.i18n.delete || "Delete") +
          "</button>";
      }
    }

    return (
      '<div class="attachment-item" data-att-id="' + att.id + '">' +
      mediaHtml(att) +
      '<div class="mms-attachment-body">' +
      '<div class="mms-attachment-name">' + filename + "</div>" +
      '<div class="mms-attachment-meta">' + meta + "</div>" +
      (note ? '<div class="mms-attachment-note">' + note + "</div>" : "") +
      (actions ? '<div class="mms-attachment-actions">' + actions + "</div>" : "") +
      "</div>" +
      "</div>"
    );
  }

  function mount(options) {
    var cfg = options || {};
    var i18n = cfg.i18n || {};
    var entityType = cfg.entityType;
    var entityId = cfg.entityId;
    var container = cfg.root ? document.querySelector(cfg.root) : null;
    if (!container || entityType == null || entityId == null) return null;

    var opts = {
      editable: cfg.editable !== false,
      canDelete: cfg.canDelete !== false,
      withSetPrimary: cfg.withSetPrimary !== false,
      i18n: i18n,
    };

    var listUrl = cfg.listUrl || "/attachments/" + entityType + "/" + entityId + "/";
    var uploadUrl = cfg.uploadUrl || UPLOAD_URL;

    function loading() {
      container.innerHTML =
        '<span class="text-muted">' + escapeHtml(i18n.loading || "Loading attachments…") + "</span>";
    }

    function empty() {
      container.innerHTML =
        '<p class="text-muted mb-0">' + escapeHtml(i18n.none || "No attachments yet.") + "</p>";
    }

    function failed() {
      container.innerHTML =
        '<p class="text-muted mms-attachment-error">' +
        escapeHtml(i18n.load_failed || "Failed to load attachments.") +
        "</p>";
    }

    async function load() {
      loading();
      try {
        var response = await fetch(listUrl, { credentials: "same-origin" });
        var data = await response.json();
        if (data.attachments && data.attachments.length > 0) {
          container.innerHTML = data.attachments
            .map(function (att) {
              return renderAttachment(att, opts);
            })
            .join("");
        } else {
          empty();
        }
      } catch (e) {
        if (window.console) console.error("Failed to load attachments:", e);
        failed();
      }
    }

    async function upload(files) {
      var isPrimaryInput = cfg.primaryInput ? document.querySelector(cfg.primaryInput) : null;
      var categorySelect = cfg.categoryInput ? document.querySelector(cfg.categoryInput) : null;
      var noteInput = cfg.noteInput ? document.querySelector(cfg.noteInput) : null;
      var isPrimary = isPrimaryInput ? isPrimaryInput.checked : false;
      var category = categorySelect ? categorySelect.value : "PRODUCT";
      var note = noteInput ? noteInput.value : "";

      var lastError = null;
      for (var i = 0; i < files.length; i++) {
        var formData = new FormData();
        formData.append("entity_type", entityType);
        formData.append("entity_id", entityId);
        formData.append("file", files[i]);
        formData.append("is_primary", isPrimary ? "true" : "false");
        formData.append("category", category);
        if (note) formData.append("note", note);
        try {
          var response = await fetch(uploadUrl, {
            method: "POST",
            body: formData,
            headers: { "X-CSRFToken": csrfToken() },
            credentials: "same-origin",
          });
          if (!response.ok) {
            var text = await response.text();
            var message = "Upload failed (" + response.status + ")";
            try {
              var err = JSON.parse(text);
              message = err.error || message;
            } catch (e) {
              /* keep the generic message */
            }
            lastError = message;
          }
        } catch (e) {
          lastError = e.message;
        }
      }
      if (lastError) {
        window.alert((i18n.upload_failed_prefix || "Upload failed: ") + lastError);
      }
      if (noteInput) noteInput.value = "";
      await load();
    }

    async function setPrimary(attId) {
      try {
        var response = await fetch("/attachments/" + attId + "/set-primary/", {
          method: "POST",
          headers: { "X-CSRFToken": csrfToken() },
          credentials: "same-origin",
        });
        if (!response.ok) {
          var text = await response.text();
          var message = "Request failed (" + response.status + ")";
          try {
            var err = JSON.parse(text);
            message = err.error || message;
          } catch (e) {
            /* keep the generic message */
          }
          window.alert(message);
          return;
        }
        await load();
      } catch (e) {
        window.alert((i18n.error_prefix || "Error: ") + e.message);
      }
    }

    async function remove(attId) {
      if (!window.confirm(i18n.confirm_delete || "Delete this attachment?")) return;
      try {
        var response = await fetch("/attachments/" + attId + "/delete/", {
          method: "POST",
          headers: { "X-CSRFToken": csrfToken() },
          credentials: "same-origin",
        });
        if (!response.ok) {
          var text = await response.text();
          var message = "Request failed (" + response.status + ")";
          try {
            var err = JSON.parse(text);
            message = err.error || message;
          } catch (e) {
            /* keep the generic message */
          }
          window.alert(message);
          return;
        }
        await load();
      } catch (e) {
        window.alert((i18n.error_prefix || "Error: ") + e.message);
      }
    }

    /* One delegated listener for the whole page: the buttons are drawn by
       this module, so they never need an inline handler. */
    container.addEventListener("click", function (event) {
      var target = event.target.closest("[data-mms-action]");
      if (!target) return;
      event.preventDefault();
      var attId = target.getAttribute("data-att-id");
      var action = target.getAttribute("data-mms-action");
      if (action === "delete") remove(attId);
      else if (action === "set-primary") setPrimary(attId);
    });

    /* The file input (when the page has one) uploads on change — unless
       the page drives the upload from a button instead. */
    if (cfg.fileInput && cfg.uploadOnChange !== false) {
      var input = document.querySelector(cfg.fileInput);
      if (input) {
        input.addEventListener("change", function () {
          if (!input.files || !input.files.length) return;
          var files = Array.prototype.slice.call(input.files);
          input.value = "";
          upload(files);
        });
      }
    }

    /* A page that drives the upload from a real <form> (the work order
       and repair officer pages): intercept the submit, post the form as
       it is, and refresh the list. The form keeps working without
       JavaScript — it posts to the same endpoint. */
    if (cfg.uploadForm) {
      var form = document.querySelector(cfg.uploadForm);
      if (form) {
        form.addEventListener("submit", function (event) {
          event.preventDefault();
          var formData = new FormData(form);
          fetch(form.action, {
            method: "POST",
            body: formData,
            headers: { "X-CSRFToken": csrfToken() },
            credentials: "same-origin",
          })
            .then(function (response) {
              return response.json().catch(function () {
                return {};
              });
            })
            .then(function (data) {
              if (data.id) {
                var fileInput = form.querySelector('input[type="file"]');
                if (fileInput) fileInput.value = "";
                var noteInput = form.querySelector('input[name="note"]');
                if (noteInput) noteInput.value = "";
                load();
              } else {
                window.alert(
                  (i18n.upload_failed_prefix || "Upload failed: ") +
                    (data.error || i18n.unknown_error || "unknown")
                );
              }
            })
            .catch(function (e) {
              window.alert((i18n.error_prefix || "Error: ") + e.message);
            });
        });
      }
    }

    /* The upload button (when the page has one). */
    if (cfg.uploadButton) {
      var button = document.querySelector(cfg.uploadButton);
      if (button) {
        button.addEventListener("click", function (event) {
          event.preventDefault();
          var input = cfg.fileInput ? document.querySelector(cfg.fileInput) : null;
          if (!input || !input.files || !input.files.length) {
            window.alert(i18n.select_first || "Please select a file first.");
            return;
          }
          var files = Array.prototype.slice.call(input.files);
          input.value = "";
          upload(files);
        });
      }
    }

    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", load);
    } else {
      load();
    }

    return { load: load, upload: upload, remove: remove, setPrimary: setPrimary };
  }

  window.MmsAttachments = {
    mount: mount,
    escapeHtml: escapeHtml,
    formatFileSize: formatFileSize,
  };
})();
