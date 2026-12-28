/* ==========================================================================
   MMS — the add-a-line button
   --------------------------------------------------------------------------
   A purchase request and a purchase order are documents with lines. The
   page starts with one line, and this adds another one when the person
   asks for it: how many lines the document has is theirs to decide, not a
   number the page guessed.

   How it works:

     * the page carries the row to copy in a <template>, with the
       formset's placeholder (lines-__prefix__-part) in its field names;
     * pressing + copies that row, puts the next number where the
       placeholder was, and puts the copy in the table;
     * the formset's own bookkeeping (TOTAL_FORMS) is told about the new
       row, because the server counts the rows it is sent.

   Removing a line renumbers nothing. The formset carries a DELETE field
   for every row, and the server skips a row that is marked for deletion:
   its errors are ignored and it is never saved. So the ✕ marks the row
   and hides it, and the lines around it keep their names — which is what
   keeps the line the person did not touch still being the line the
   server reads.

   The last line stays: a document always keeps one. Without JavaScript
   the page still shows one line and posts it exactly as it did before —
   the button is an addition, not a requirement.
   ========================================================================== */
(function () {
  "use strict";

  function mount(root) {
    var rows = root.querySelector("[data-formset-rows]") || root;
    var template = root.querySelector("[data-formset-template]");
    var addButton = root.querySelector("[data-formset-add]");
    var total = root.querySelector("input[name$='-TOTAL_FORMS']");
    if (!template || !addButton || !total) return;

    function nextIndex() {
      var value = parseInt(total.value, 10);
      return isNaN(value) ? 0 : value;
    }

    // The row the page will copy, with the formset's placeholder put
    // back as the number this row will have.
    function copyOf(index) {
      var holder = document.createElement("template");
      holder.innerHTML = template.innerHTML.replace(/__prefix__/g, String(index));
      return holder.content;
    }

    function theRows() {
      return rows.querySelectorAll("[data-formset-row]");
    }

    function isHidden(row) {
      return row.style.display === "none" || row.hidden;
    }

    function add() {
      var index = nextIndex();
      rows.appendChild(copyOf(index));
      total.value = String(index + 1);
      refresh();
    }

    function remove(row) {
      // The formset's own DELETE field. The server skips a row that is
      // marked for deletion, so the lines around it keep their names.
      var marker = row.querySelector("input[name$='-DELETE']");
      if (marker) marker.value = "True";
      row.style.display = "none";
      refresh();
    }

    // A document always keeps one line: the ✕ on the last one is put
    // away, so the document cannot be emptied by a stray press.
    function refresh() {
      var visible = [];
      var all = theRows();
      for (var i = 0; i < all.length; i++) {
        if (!isHidden(all[i])) visible.push(all[i]);
      }
      var buttons = root.querySelectorAll("[data-formset-remove]");
      for (var j = 0; j < buttons.length; j++) {
        var button = buttons[j];
        var row = button.closest("[data-formset-row]");
        var last = visible.length <= 1 && row && !isHidden(row);
        button.hidden = !!last;
        button.disabled = !!last;
      }
    }

    addButton.addEventListener("click", function (event) {
      event.preventDefault();
      add();
    });

    root.addEventListener("click", function (event) {
      var button = event.target.closest("[data-formset-remove]");
      if (!button || !root.contains(button)) return;
      event.preventDefault();
      var row = button.closest("[data-formset-row]");
      if (row) remove(row);
    });

    refresh();
  }

  function enhance(scope) {
    var root = scope || document;
    var sets = root.querySelectorAll ? root.querySelectorAll("[data-formset]") : [];
    for (var i = 0; i < sets.length; i++) {
      mount(sets[i]);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      enhance(document);
    });
  } else {
    enhance(document);
  }

  window.MmsFormset = { enhance: enhance };
})();
