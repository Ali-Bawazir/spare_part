/* ==========================================================================
   MMS — the part picker
   --------------------------------------------------------------------------
   A catalogue of parts is long, and a dropdown of three hundred entries is
   not a way to find a bearing. This puts a search box above the part
   select: type a name or a SKU and the list narrows; tap a result and the
   part is picked.

   The select does the work. The form still posts a part id, the live
   stock card still listens for the select's change, and without
   JavaScript the select works exactly as it did. The search only makes
   the long list findable.

   Two rules keep it honest:

     * a selection that no longer matches the search is cleared, so the
       form can never submit a part the person did not pick;
     * picking a result sets the select and fires its change, so the
       stock card, the quantity warning and the history all refresh the
       way they do when the select is used directly.
   ========================================================================== */
(function () {
  "use strict";

  var RESULTS_LIMIT = 8;

  function text(node) {
    return node ? (node.textContent || "").replace(/\s+/g, " ").trim() : "";
  }

  // The strings come from the page, in the page's language. A page may
  // carry more than one block of them, so they are all read and merged.
  function strings() {
    var blocks = document.querySelectorAll("script[type='application/json'][id]");
    var out = {};
    for (var i = 0; i < blocks.length; i++) {
      try {
        var parsed = JSON.parse(blocks[i].textContent);
        if (parsed && typeof parsed === "object") {
          for (var key in parsed) {
            if (Object.prototype.hasOwnProperty.call(parsed, key)) {
              out[key] = parsed[key];
            }
          }
        }
      } catch (e) {
        // A block that is not JSON is not this script's business.
      }
    }
    return out;
  }

  function mount(root) {
    var input = root.querySelector("[data-part-search]");
    var select = root.querySelector("[data-part-select]");
    var results = root.querySelector("[data-part-results]");
    var count = root.querySelector("[data-part-count]");
    if (!input || !select || !results) return;

    var original = Array.prototype.slice.call(select.options);
    // What each option can be found by: its name and its SKU, and the
    // stock it has, so the result list can say both.
    var entries = original.map(function (option) {
      var label = option.getAttribute("data-label") || option.textContent || "";
      return {
        option: option,
        value: option.value,
        label: label,
        search: (
          option.getAttribute("data-search") || label
        ).toLowerCase(),
        stock: option.getAttribute("data-stock") || "",
      };
    });
    var total = entries.length;
    var T = strings();

    function say(matches) {
      if (!count) return;
      if (!matches) {
        count.textContent = "";
        return;
      }
      if (matches === 1) {
        count.textContent = T.part_search_one || "1 part";
        return;
      }
      count.textContent = (T.part_search_count || "%(shown)s of %(total)s parts")
        .replace("%(shown)s", matches)
        .replace("%(total)s", total);
    }

    function currentQuery() {
      return (input.value || "").trim().toLowerCase();
    }

    // Put the matching options back into the select, so the native
    // picker on a phone shows only those.
    function narrow(query) {
      var selected = select.value;
      var matches = [];
      var kept = [];
      entries.forEach(function (entry) {
        if (query && entry.search.indexOf(query) === -1) return;
        matches.push(entry);
        kept.push(entry.option);
      });

      // A selection that no longer matches is not a choice the person
      // made — it is a leftover. Clear it.
      var stillThere = false;
      matches.forEach(function (entry) {
        if (entry.value && entry.value === selected) stillThere = true;
      });
      if (selected && !stillThere) {
        select.value = "";
        select.dispatchEvent(new Event("change", { bubbles: true }));
      }

      // Rebuild the select's options from the originals.
      var originalSelect = select;
      while (originalSelect.firstChild) {
        originalSelect.removeChild(originalSelect.firstChild);
      }
      kept.forEach(function (option) {
        originalSelect.appendChild(option);
      });
      if (selected && stillThere) select.value = selected;

      say(matches.length);
      return matches;
    }

    function draw(matches) {
      results.innerHTML = "";
      if (!matches.length) {
        var empty = document.createElement("li");
        empty.className = "mms-part-picker__empty";
        empty.textContent = T.part_no_match || "No part matches";
        results.appendChild(empty);
        results.hidden = false;
        return;
      }
      matches.slice(0, RESULTS_LIMIT).forEach(function (entry) {
        if (!entry.value) return;
        var item = document.createElement("li");
        var button = document.createElement("button");
        button.type = "button";
        button.className = "mms-part-picker__result";
        button.setAttribute("data-part-value", entry.value);
        var name = document.createElement("span");
        name.className = "mms-part-picker__name";
        name.textContent = entry.label;
        button.appendChild(name);
        if (entry.stock) {
          var stock = document.createElement("span");
          stock.className = "mms-part-picker__stock";
          stock.textContent = entry.stock;
          button.appendChild(stock);
        }
        item.appendChild(button);
        results.appendChild(item);
      });
      results.hidden = false;
    }

    function search() {
      var query = currentQuery();
      var matches = narrow(query);
      draw(matches);
    }

    input.addEventListener("input", search);
    input.addEventListener("search", search);

    results.addEventListener("click", function (event) {
      var button = event.target.closest("[data-part-value]");
      if (!button) return;
      event.preventDefault();
      var value = button.getAttribute("data-part-value");
      select.value = value;
      select.dispatchEvent(new Event("change", { bubbles: true }));
      results.hidden = true;
      input.blur();
    });

    // Leaving the search box puts the list away again.
    document.addEventListener("click", function (event) {
      if (!root.contains(event.target)) results.hidden = true;
    });

    say(total);
  }

  function enhance(root) {
    var scope = root || document;
    var pickers = scope.querySelectorAll
      ? scope.querySelectorAll("[data-part-picker]")
      : [];
    for (var i = 0; i < pickers.length; i++) {
      var picker = pickers[i];
      if (picker.hasAttribute("data-part-picker-ready")) continue;
      picker.setAttribute("data-part-picker-ready", "");
      mount(picker);
    }
  }

  window.MmsPartPicker = { enhance: enhance };

  function start() {
    enhance(document);
    if (window.MutationObserver) {
      var observer = new MutationObserver(function (records) {
        for (var i = 0; i < records.length; i++) {
          var added = records[i].addedNodes;
          for (var n = 0; n < added.length; n++) {
            var node = added[n];
            if (node.nodeType !== 1) continue;
            if (node.matches && node.matches("[data-part-picker]")) {
              enhance(node);
            } else if (node.querySelectorAll) {
              enhance(node);
            }
          }
        }
      });
      observer.observe(document.body, { childList: true, subtree: true });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
