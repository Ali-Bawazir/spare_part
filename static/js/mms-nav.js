/* ==========================================================================
   MMS — application shell
   --------------------------------------------------------------------------
   The drawer, the collapsible navigation sections and their state. The
   behaviour is unchanged; it only lives in a file now instead of inline
   in the base template, so the template stays readable and the browser
   can cache it.
   ========================================================================== */
(function () {
  "use strict";

  var app = document.getElementById("mms-app");
  var toggle = document.getElementById("mms-nav-toggle");
  var backdrop = document.getElementById("mms-nav-backdrop");
  if (!app || !toggle) return;
  var mq = window.matchMedia("(min-width: 1024px)");
  function closeNav() {
    app.classList.remove("mms-nav-open");
    document.body.classList.remove("mms-nav-locked");
    toggle.setAttribute("aria-expanded", "false");
  }
  function openNav() {
    app.classList.add("mms-nav-open");
    document.body.classList.add("mms-nav-locked");
    toggle.setAttribute("aria-expanded", "true");
  }
  toggle.addEventListener("click", function () {
    if (app.classList.contains("mms-nav-open")) closeNav();
    else openNav();
  });
  if (backdrop) backdrop.addEventListener("click", closeNav);
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") closeNav();
  });
  function onMediaChange(e) {
    if (e.matches) closeNav();
  }
  if (mq.addEventListener) mq.addEventListener("change", onMediaChange);
  else if (mq.addListener) mq.addListener(onMediaChange);
  var side = document.getElementById("mms-sidebar");
  if (side) {
    var nav = side.querySelector(".mms-nav");
    if (nav) {
      var navUser = document.body.getAttribute("data-nav-user") || "anon";
      var storageKey = "mms.nav.section.state.v2." + navUser;
      var collapsibleEnabled = false;
      function sectionLinks(section) {
        var links = [];
        var cur = section.nextElementSibling;
        while (cur && !cur.classList.contains("mms-nav-section")) {
          if (cur.classList.contains("mms-nav-link")) links.push(cur);
          cur = cur.nextElementSibling;
        }
        return links;
      }
      function setSectionState(section, expanded) {
        var links = sectionLinks(section);
        if (!links.length) return;
        section.classList.toggle("is-collapsed", !expanded);
        section.setAttribute("aria-expanded", expanded ? "true" : "false");
        for (var i = 0; i < links.length; i++) {
          links[i].style.display = expanded ? "" : "none";
        }
      }
      function loadSectionState() {
        try {
          return JSON.parse(localStorage.getItem(storageKey) || "{}");
        } catch (_e) {
          return {};
        }
      }
      function setSectionInteractive(section, interactive) {
        if (!interactive) {
          section.removeAttribute("role");
          section.removeAttribute("tabindex");
          return;
        }
        section.setAttribute("role", "button");
        section.setAttribute("tabindex", "0");
      }
      function sectionKey(section) {
        return section.getAttribute("data-section") || (section.textContent || "").trim();
      }
      function saveSectionState() {
        var data = {};
        for (var i = 0; i < sections.length; i++) {
          var key = sectionKey(sections[i]);
          if (!key) continue;
          data[key] = sections[i].getAttribute("aria-expanded") !== "false";
        }
        try {
          localStorage.setItem(storageKey, JSON.stringify(data));
        } catch (_e) {}
      }
      var sections = nav.querySelectorAll(".mms-nav-section");
      function hydrateSectionState() {
        collapsibleEnabled = true; // enable collapsible sections on all screen sizes
        nav.classList.toggle("mms-nav--collapsible", collapsibleEnabled);
        var persistedState = collapsibleEnabled ? loadSectionState() : {};
        for (var i = 0; i < sections.length; i++) {
          var section = sections[i];
          var links = sectionLinks(section);
          if (!links.length) continue;
          setSectionInteractive(section, collapsibleEnabled);
          var key = sectionKey(section);
          var expanded = collapsibleEnabled
            ? (persistedState.hasOwnProperty(key) ? !!persistedState[key] : true)
            : true;
          setSectionState(section, expanded);
        }
        // Keep the section that contains the current page visible.
        var activeLink = nav.querySelector(".mms-nav-link.is-active");
        if (activeLink) {
          var sec = activeLink.previousElementSibling;
          while (sec && !sec.classList.contains("mms-nav-section")) {
            sec = sec.previousElementSibling;
          }
          if (sec) setSectionState(sec, true);
        }
        if (collapsibleEnabled) saveSectionState();
      }
      hydrateSectionState();
      nav.addEventListener("click", function (e) {
        if (!collapsibleEnabled) return;
        var section = e.target.closest(".mms-nav-section");
        if (!section || !nav.contains(section)) return;
        var expanded = section.getAttribute("aria-expanded") !== "false";
        setSectionState(section, !expanded);
        saveSectionState();
      });
      nav.addEventListener("keydown", function (e) {
        if (!collapsibleEnabled) return;
        if (e.key !== "Enter" && e.key !== " ") return;
        var section = e.target.closest(".mms-nav-section");
        if (!section || !nav.contains(section)) return;
        e.preventDefault();
        var expanded = section.getAttribute("aria-expanded") !== "false";
        setSectionState(section, !expanded);
        saveSectionState();
      });
      function onCollapsibleMediaChange() {
        hydrateSectionState();
      }
      if (mq.addEventListener) mq.addEventListener("change", onCollapsibleMediaChange);
      else if (mq.addListener) mq.addListener(onCollapsibleMediaChange);
    }
    side.querySelectorAll("a[href]").forEach(function (a) {
      a.addEventListener("click", function () {
        if (!mq.matches) closeNav();
      });
    });
  }
})();
