/* ==========================================================================
   MMS — table labels for the stacked (phone) layout
   --------------------------------------------------------------------------
   On a phone the wide tables become a stack of label/value rows (see
   mms-tables.css). A value can only carry its column name if the table
   header is still around, so this script copies the header text into a
   `data-label` attribute on every cell of the same column.

   It is progressive: without JavaScript the table stays a horizontally
   scrollable table — every column is reachable, just not as comfortable.
   Nothing here touches the values, the links or the forms in the cells.
   ========================================================================== */
(function () {
  "use strict";

  var LABELLED = "mmsTableLabelled";

  function headerLabels(table) {
    var head = table.tHead || table.querySelector("thead");
    if (!head) return null;
    var cells = head.querySelectorAll("tr:first-child > th");
    if (!cells.length) return null;
    var labels = [];
    for (var i = 0; i < cells.length; i++) {
      var text = (cells[i].textContent || "").replace(/\s+/g, " ").trim();
      labels.push(text);
    }
    return labels;
  }

  function labelCell(cell, label) {
    if (!label) return;
    cell.setAttribute("data-label", label);
  }

  function enhanceTable(table) {
    if (!table || table.hasAttribute(LABELLED)) return;
    var labels = headerLabels(table);
    if (!labels) return;
    table.setAttribute(LABELLED, "");

    // A table whose header row names nothing is not a grid — it is a
    // list of label/value pairs (the cost breakdown). It is marked, so
    // the phone layout can keep the two side by side instead of
    // stacking the label above the value.
    var named = false;
    for (var n = 0; n < labels.length; n++) {
      if (labels[n]) { named = true; break; }
    }
    if (!named) {
      table.setAttribute("data-mms-table", "plain");
      return;
    }

    table.setAttribute("data-mms-table", "cards");

    var rows = table.querySelectorAll("tbody > tr");
    for (var r = 0; r < rows.length; r++) {
      var cells = rows[r].children;
      for (var c = 0; c < cells.length && c < labels.length; c++) {
        var cell = cells[c];
        if (cell.tagName !== "TD") continue;
        labelCell(cell, labels[c]);
      }
    }
  }

  function enhance(root) {
    var scope = root || document;
    var tables = scope.querySelectorAll ? scope.querySelectorAll("table.mms-table") : [];
    for (var i = 0; i < tables.length; i++) enhanceTable(tables[i]);
  }

  function start() {
    enhance(document);
    // Tables that arrive later (ajax-rendered panels) are picked up too.
    if (window.MutationObserver) {
      var observer = new MutationObserver(function (records) {
        for (var i = 0; i < records.length; i++) {
          var added = records[i].addedNodes;
          for (var n = 0; n < added.length; n++) {
            var node = added[n];
            if (node.nodeType !== 1) continue;
            if (node.matches && node.matches("table.mms-table")) {
              enhanceTable(node);
            } else if (node.querySelectorAll) {
              enhance(node);
            }
          }
        }
      });
      observer.observe(document.body, { childList: true, subtree: true });
    }
  }

  window.MmsTables = { enhance: enhance, enhanceTable: enhanceTable };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
