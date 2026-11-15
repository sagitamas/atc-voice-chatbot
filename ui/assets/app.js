// Browser-side helpers for the UI (Dash loads every file in ui/assets/ automatically)

// Push-to-talk (the Push-to-talk pilot and Push-to-talk controller pages): hold Space or the on-screen button.
// The page's button has data-ptt="<prefix>"; press / release set the stores "<prefix>-down" /
// "<prefix>-up" and the Python callbacks do the rest.
// seq = the press's timestamp, so the server can match a release to its press.
(function () {
  let down = false;
  let seq = 0;
  let active = null; // the button being held

  function button() { return document.querySelector(".ptt-button[data-ptt]"); }
  function typing(el) { // Space in an editable text field types a space, it doesn't transmit
    // Only editable fields count: Dash 4 dropdowns keep the focus on a hidden read-only
    // <input class="dash-dropdown-focus-target"> after a selection – that must not block Space.
    return el && el.closest &&
      el.closest("textarea:not([readonly]), [contenteditable='true'], " +
                 "input:not([readonly]):not([type=checkbox]):not([type=radio]):not([type=button])");
  }
  function send(suffix) {
    if (active && window.dash_clientside && window.dash_clientside.set_props) {
      window.dash_clientside.set_props(active.dataset.ptt + suffix, { data: { seq: seq } });
    }
  }
  function press() {
    const b = button();
    if (down || !b) return;
    down = true;
    active = b;
    seq = Date.now();
    b.classList.add("on"); // instant feedback, before the server answers
    send("-down");
  }
  function release() {
    if (!down) return;
    down = false;
    if (active) active.classList.remove("on");
    send("-up");
  }

  // Capture phase on window: we see Space before any page element (dropdown, button) can react
  window.addEventListener("keydown", function (e) {
    if (e.code !== "Space" || !button() || typing(e.target)) return;
    e.preventDefault(); // no page scrolling, no "click" on a focused button
    e.stopPropagation(); // no dropdown opening on Space
    if (!e.repeat) press();
  }, true);
  window.addEventListener("keyup", function (e) {
    if (e.code !== "Space" || !button()) return;
    if (!typing(e.target)) {
      e.preventDefault();
      e.stopPropagation();
    }
    release();
  }, true);
  window.addEventListener("blur", release); // window lost focus while holding: stop transmitting

  document.addEventListener("pointerdown", function (e) {
    if (e.target.closest && e.target.closest(".ptt-button[data-ptt]")) {
      e.preventDefault();
      press();
    }
  });
  document.addEventListener("pointerup", release);
  document.addEventListener("pointercancel", release);
})();
