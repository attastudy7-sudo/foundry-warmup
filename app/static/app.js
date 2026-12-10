/* Progressive enhancement. Without this file every action is a normal form post. */
(function () {
  "use strict";

  document.documentElement.classList.add("js");
  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  var smallScreen = window.matchMedia("(max-width: 860px)");

  function $(selector, from) { return (from || document).querySelector(selector); }
  function $$(selector, from) { return Array.prototype.slice.call((from || document).querySelectorAll(selector)); }

  /* ---- Toasts ------------------------------------------------------------ */

  function dismiss(toast) {
    toast.classList.add("is-leaving");
    setTimeout(function () { toast.remove(); }, 300);
  }

  function arm(toast) {
    // Errors stay until dismissed; confirmations leave on their own.
    if (toast.classList.contains("toast-error")) return;
    var timer;
    function start() { timer = setTimeout(function () { dismiss(toast); }, 5000); }
    toast.addEventListener("pointerenter", function () { clearTimeout(timer); });
    toast.addEventListener("pointerleave", start);
    start();
  }

  function addToast(toast) {
    $("#toasts").appendChild(toast);
    arm(toast);
  }

  function errorToast(message) {
    var toast = document.createElement("div");
    toast.className = "toast toast-error";
    var text = document.createElement("p");
    text.textContent = message;
    var close = document.createElement("button");
    close.type = "button";
    close.className = "iconbtn toast-close";
    close.setAttribute("aria-label", "Dismiss");
    close.textContent = "×";
    toast.append(text, close);
    addToast(toast);
  }

  /* ---- Mobile drawer ----------------------------------------------------- */

  function setNav(open) {
    var opener = $("[data-nav-open]");
    if (!opener) return;
    document.body.classList.toggle("nav-open", open);
    opener.setAttribute("aria-expanded", String(open));
    $("#main").inert = open;
    $(".mobilebar").inert = open;
    if (open) {
      // The drawer is focusable only once it has become visible.
      requestAnimationFrame(function () { $(".side-close").focus(); });
    } else {
      opener.focus();
    }
  }

  /* ---- Live updates for the current list --------------------------------- */

  var queue = Promise.resolve();
  var pending = 0;
  var editing = null;    // the label being edited in place
  var drag = null;       // the item being carried
  var pointerDown = false;
  var held = null;       // a server update waiting for the user to finish

  // Replacing the page under someone's hands would lose their edit or click.
  function busy() { return Boolean(editing || drag || pointerDown); }

  function flush() {
    if (!held || busy() || pending) return;
    var doc = held;
    held = null;
    render(doc);
  }

  function nameItems() {
    // Named elements glide to their new position during a view transition.
    $$(".item").slice(0, 60).forEach(function (item) {
      item.style.viewTransitionName = "item-" + item.dataset.id;
    });
  }
  function unnameItems() {
    $$(".item").forEach(function (item) { item.style.viewTransitionName = ""; });
  }

  function takeToasts(doc) {
    $$(".toast", doc).forEach(function (toast) { addToast(document.adoptNode(toast)); });
  }

  function render(doc) {
    var main = $("#main");
    var before = $(".page", main);
    var wasOpen = before ? Number(before.dataset.open) : 0;

    function apply() {
      var focused = document.activeElement;
      var focusId = focused && main.contains(focused) ? focused.id : "";
      var draft = $("#new-item") ? $("#new-item").value : "";

      main.classList.remove("enter");
      main.innerHTML = $("#main", doc).innerHTML;
      var nav = $("#side-nav");
      var scroll = nav.scrollTop;
      nav.innerHTML = $("#side-nav", doc).innerHTML;
      nav.scrollTop = scroll;
      document.title = doc.title;

      var input = $("#new-item");
      if (input) input.value = draft;
      if (focusId) {
        var next = document.getElementById(focusId);
        // A rename or edit field that was just saved is closed again.
        if (next && (next.tagName === "SUMMARY" || !next.closest("details"))) next.focus({ preventScroll: true });
        else if (input) input.focus({ preventScroll: true });
      }
    }

    function after() {
      unnameItems();
      var page = $(".page", main);
      if (page && wasOpen > 0 && Number(page.dataset.open) === 0 && Number(page.dataset.done) > 0) {
        celebrate(page);
      }
    }

    takeToasts(doc);

    if (!document.startViewTransition || reduceMotion.matches) {
      apply();
      after();
      return;
    }
    nameItems();
    document.startViewTransition(function () {
      apply();
      nameItems();
    }).finished.then(after, after);
  }

  function submitLive(form, submitter) {
    var url = form.getAttribute("action");
    var body = new URLSearchParams(new FormData(form));
    var kind = form.getAttribute("data-live");
    var item = form.closest(".item");

    held = null; // this request's response supersedes it

    // Respond to the press immediately; the server's version follows.
    if (kind === "add") {
      form.elements.text.value = "";
    } else if (kind === "toggle" && item) {
      var done = item.classList.toggle("is-done");
      if (submitter) submitter.setAttribute("aria-pressed", String(done));
    }

    function undo() {
      if (kind === "toggle" && item) {
        var done = item.classList.toggle("is-done");
        if (submitter) submitter.setAttribute("aria-pressed", String(done));
      }
      if (kind === "add" && form.elements.text.value === "") form.elements.text.value = body.get("text");
      if (form.restore) form.restore();
    }

    // One request at a time, so the last response reflects every action.
    pending += 1;
    queue = queue.then(function () {
      return fetch(url, { method: "POST", body: body, credentials: "same-origin" })
        .then(function (response) {
          // Signed out or an expired page: let the browser show it properly.
          if (!response.ok || new URL(response.url).pathname !== location.pathname) {
            location.assign(response.ok ? response.url : location.href);
            return;
          }
          return response.text().then(function (html) {
            var doc = new DOMParser().parseFromString(html, "text/html");
            // Let the tick finish drawing before the row moves.
            var pause = kind === "toggle" && !reduceMotion.matches ? 260 : 0;
            return new Promise(function (resolve) {
              setTimeout(function () {
                pending -= 1;
                if (pending === 0 && !busy()) render(doc);
                else {
                  takeToasts(doc);
                  if (pending === 0) held = doc;
                }
                resolve();
              }, pause);
            });
          });
        })
        .catch(function () {
          pending = Math.max(0, pending - 1);
          undo();
          errorToast("Could not reach the server. Check your connection and try again.");
        });
    });
  }

  /* ---- In-place editing -------------------------------------------------- */

  function formFor(label) {
    var item = label.closest(".item");
    return item ? $(".edit form", item) : $(".pop form");
  }

  function startEdit(label) {
    if (editing === label) return;
    editing = label;
    label.original = label.textContent;
    try { label.contentEditable = "plaintext-only"; }
    catch (error) { label.contentEditable = "true"; }
    label.setAttribute("role", "textbox");
    label.setAttribute("aria-label", label.closest(".item") ? "Item text" : "List name");
    label.classList.add("is-editing");
    label.focus({ preventScroll: true });
    // Caret at the end, ready to keep typing.
    var range = document.createRange();
    range.selectNodeContents(label);
    range.collapse(false);
    var selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  function endEdit(save) {
    var label = editing;
    if (!label) return;
    var original = label.original;
    var value = label.textContent.replace(/\s+/g, " ").trim();

    if (save && value.length > Number(label.dataset.max)) {
      errorToast("Use no more than " + label.dataset.max + " characters.");
      return;
    }
    editing = null;
    label.removeAttribute("contenteditable");
    label.removeAttribute("role");
    label.removeAttribute("aria-label");
    label.classList.remove("is-editing");
    window.getSelection().removeAllRanges();

    // Escape, no change, or emptied: put the old text back.
    if (!save || !value || value === original) {
      label.textContent = original;
      flush();
      return;
    }
    label.textContent = value;
    var form = formFor(label);
    var field = $("input:not([type=hidden])", form);
    field.value = value;
    form.restore = function () { label.textContent = original; field.value = original; };
    form.requestSubmit();
  }

  /* ---- Drag to reorder --------------------------------------------------- */

  // Items only move among their own kind: done items stay at the bottom.
  function groupOf(item) {
    var done = item.classList.contains("is-done");
    return $$(".item", item.parentNode).filter(function (other) {
      return other.classList.contains("is-done") === done;
    });
  }

  function announce(item) {
    var group = groupOf(item);
    $("#announce").textContent = "Moved to position " + (group.indexOf(item) + 1) + " of " + group.length + ".";
  }

  function saveOrder(previous) {
    var form = $("#reorder");
    var list = $(".items");
    $$("input[name=order]", form).forEach(function (input) { input.remove(); });
    $$(".item", list).forEach(function (item) {
      var input = document.createElement("input");
      input.type = "hidden";
      input.name = "order";
      input.value = item.dataset.id;
      form.appendChild(input);
    });
    form.restore = function () { previous.forEach(function (item) { list.appendChild(item); }); };
    form.requestSubmit();
  }

  function pressItem(event) {
    if (drag || editing || !event.isPrimary || event.button !== 0) return;
    var item = event.target.closest && event.target.closest(".item");
    if (!item) return;
    var onGrip = event.target.closest(".grip");
    // A finger drags by the grip only, so the rest of the row still scrolls.
    if (!onGrip && (event.pointerType !== "mouse" || event.target.closest("button, summary, input, a, form"))) return;
    drag = { item: item, id: event.pointerId, x: event.clientX, y: event.clientY, startY: event.clientY + window.scrollY, active: false };
  }

  function lift() {
    var item = drag.item;
    drag.group = groupOf(item);
    drag.from = drag.to = drag.group.indexOf(item);
    drag.boxes = drag.group.map(function (other) {
      var box = other.getBoundingClientRect();
      return { top: box.top + window.scrollY, bottom: box.bottom + window.scrollY };
    });
    var gap = parseFloat(getComputedStyle(item.parentNode).rowGap) || 0;
    drag.step = drag.boxes[drag.from].bottom - drag.boxes[drag.from].top + gap;
    drag.active = true;
    item.setPointerCapture(drag.id);
    item.parentNode.classList.add("is-sorting");
    item.classList.add("is-dragging");
    document.body.classList.add("is-grabbing");
    autoScroll();
  }

  function place() {
    var own = drag.boxes[drag.from];
    var dy = drag.pointerY + window.scrollY - drag.startY;
    // Resist, rather than stop dead, past either end of the group.
    var min = drag.boxes[0].top - own.top;
    var max = drag.boxes[drag.boxes.length - 1].bottom - own.bottom;
    if (dy < min) dy = min + (dy - min) * 0.2;
    if (dy > max) dy = max + (dy - max) * 0.2;
    drag.item.style.transform = "translateY(" + dy + "px)";

    // A neighbour gives way once the leading edge passes its middle.
    var to = drag.from;
    drag.boxes.forEach(function (box, index) {
      var middle = (box.top + box.bottom) / 2;
      if (index > drag.from && own.bottom + dy > middle) to = Math.max(to, index);
      if (index < drag.from && own.top + dy < middle) to = Math.min(to, index);
    });
    drag.to = to;
    drag.group.forEach(function (other, index) {
      if (other === drag.item) return;
      var shift = 0;
      if (index > drag.from && index <= to) shift = -drag.step;
      if (index < drag.from && index >= to) shift = drag.step;
      other.style.transform = shift ? "translateY(" + shift + "px)" : "";
    });
  }

  function autoScroll() {
    if (!drag || !drag.active || drag.dropping) return;
    var edge = 70;
    var speed = 0;
    if (drag.pointerY < edge) speed = -(edge - drag.pointerY) / 5;
    else if (drag.pointerY > window.innerHeight - edge) speed = (drag.pointerY - window.innerHeight + edge) / 5;
    if (speed) {
      window.scrollBy(0, speed);
      place();
    }
    requestAnimationFrame(autoScroll);
  }

  function moveItem(event) {
    if (!drag || drag.dropping || event.pointerId !== drag.id) return;
    // The release can get lost (outside the window, a system dialog).
    if (!(event.buttons & 1)) {
      pointerDown = false;
      drop(false);
      return;
    }
    drag.pointerY = event.clientY;
    if (!drag.active) {
      if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 5) return;
      lift();
    }
    place();
  }

  function drop(commit) {
    if (!drag || drag.dropping) return;
    if (!drag.active) { drag = null; return; }
    drag.dropping = true;
    var current = drag;
    var item = current.item;
    var own = current.boxes[current.from];
    var to = commit ? current.to : current.from;
    var rest = 0;
    if (to > current.from) rest = current.boxes[to].bottom - own.bottom;
    if (to < current.from) rest = current.boxes[to].top - own.top;
    if (!commit) current.group.forEach(function (other) { if (other !== item) other.style.transform = ""; });

    item.classList.add("is-settling");
    item.style.transform = "translateY(" + rest + "px)";
    document.body.classList.remove("is-grabbing");

    // Swallow the click that follows a mouse drag.
    swallowClick = true;
    setTimeout(function () { swallowClick = false; }, 50);

    setTimeout(function () {
      var list = item.parentNode;
      var previous = $$(".item", list);
      list.classList.remove("is-sorting");
      current.group.forEach(function (other) { other.style.transform = ""; });
      item.classList.remove("is-dragging", "is-settling");
      if (to !== current.from) {
        var target = current.group[to];
        list.insertBefore(item, to > current.from ? target.nextSibling : target);
      }
      drag = null;
      if (to !== current.from) {
        announce(item);
        saveOrder(previous);
      } else {
        flush();
      }
    }, reduceMotion.matches ? 0 : 200);
  }

  var swallowClick = false;

  function nudge(grip, step) {
    var item = grip.closest(".item");
    var group = groupOf(item);
    var target = group[group.indexOf(item) + step];
    if (!target) return;
    var previous = $$(".item", item.parentNode);
    item.parentNode.insertBefore(item, step > 0 ? target.nextSibling : target);
    grip.focus();
    announce(item);
    saveOrder(previous);
  }

  /* ---- Delight ----------------------------------------------------------- */

  function celebrate(page) {
    if (reduceMotion.matches) return;
    var ring = $(".list-head .ring", page);
    if (!ring || !ring.animate) return;
    var box = ring.getBoundingClientRect();
    var x = box.left + box.width / 2;
    var y = box.top + box.height / 2;
    for (var i = 0; i < 36; i++) {
      var bit = document.createElement("span");
      bit.className = "confetti tone-" + (i % 6);
      bit.setAttribute("aria-hidden", "true");
      bit.style.left = x + "px";
      bit.style.top = y + "px";
      document.body.appendChild(bit);
      var angle = Math.random() * Math.PI * 2;
      var reach = 60 + Math.random() * 140;
      var dx = Math.cos(angle) * reach;
      var dy = Math.sin(angle) * reach * 0.7;
      var spin = Math.random() * 720 - 360;
      var flight = bit.animate(
        [
          { transform: "translate(0,0) rotate(0deg) scale(0.6)", opacity: 1 },
          { transform: "translate(" + dx + "px," + dy + "px) rotate(" + spin / 2 + "deg) scale(1)", opacity: 1, offset: 0.45 },
          { transform: "translate(" + dx * 1.15 + "px," + (dy + 130) + "px) rotate(" + spin + "deg) scale(0.8)", opacity: 0 }
        ],
        { duration: 900 + Math.random() * 500, easing: "cubic-bezier(0.23, 1, 0.32, 1)", fill: "forwards" }
      );
      flight.onfinish = bit.remove.bind(bit);
    }
  }

  /* ---- Wiring (delegated, so it survives live updates) ------------------- */

  document.addEventListener("DOMContentLoaded", function () {
    $$(".toast").forEach(arm);

    document.addEventListener("submit", function (event) {
      var form = event.target;
      if (!form.hasAttribute("data-live") || !window.fetch) return;
      event.preventDefault();
      submitLive(form, event.submitter);
    });

    document.addEventListener("pointerdown", function (event) {
      pointerDown = true;
      pressItem(event);
    });
    document.addEventListener("pointermove", moveItem);
    function release(commit) {
      return function (event) {
        pointerDown = false;
        if (drag && event.pointerId === drag.id) drop(commit);
        // After the click this release produces has been handled.
        setTimeout(flush, 0);
      };
    }
    document.addEventListener("pointerup", release(true));
    document.addEventListener("pointercancel", release(false));

    // Leaving the label saves it.
    document.addEventListener("focusout", function (event) {
      if (editing && event.target === editing) endEdit(true);
    });
    document.addEventListener("paste", function (event) {
      if (!editing || event.target.closest(".is-editing") !== editing) return;
      event.preventDefault();
      document.execCommand("insertText", false, event.clipboardData.getData("text/plain").replace(/\s+/g, " "));
    });

    document.addEventListener("click", function (event) {
      var target = event.target;
      if (swallowClick) {
        event.preventDefault();
        swallowClick = false;
        return;
      }
      var trigger = target.closest(".edit > summary, .pop > summary");
      if (trigger) {
        // Edit the label itself instead of opening the fallback form.
        event.preventDefault();
        var item = trigger.closest(".item");
        startEdit(item ? $(".strike", item) : $(".title-text"));
        return;
      }
      var label = target.closest(".strike, .title-text");
      if (label) {
        startEdit(label);
        return;
      }
      if (target.closest(".toast-close")) dismiss(target.closest(".toast"));
      else if (target.closest("[data-nav-open]")) setNav(true);
      else if (target.closest("[data-nav-close]")) setNav(false);
    });

    document.addEventListener("keydown", function (event) {
      if (editing && event.target === editing) {
        if (event.isComposing) return;
        if (event.key === "Enter" || event.key === "Escape") {
          event.preventDefault();
          var item = editing.closest(".item");
          var button = item ? $(".edit > summary", item) : $(".pop > summary");
          var save = event.key === "Enter";
          endEdit(save);
          if (!editing) button.focus({ preventScroll: true });
        }
        return;
      }
      var grip = event.target.closest && event.target.closest(".grip");
      if (grip && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
        event.preventDefault();
        nudge(grip, event.key === "ArrowUp" ? -1 : 1);
        return;
      }
      if (event.key !== "Escape") return;
      if (drag) drop(false);
      else if (document.body.classList.contains("nav-open")) setNav(false);
    });

    smallScreen.addEventListener("change", function () {
      if (!smallScreen.matches && document.body.classList.contains("nav-open")) setNav(false);
    });
  });
})();
