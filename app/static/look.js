// look.js: dark or light, decided before the page is drawn, so nothing flashes.
// It follows the device, unless this browser was told otherwise under Settings. A device that
// says nothing about it gets the dark one.
"use strict";
const LOOK = "mm-look", lightDevice = window.matchMedia("(prefers-color-scheme: light)");
function applyLook() {
  let own = null; try { own = localStorage.getItem(LOOK); } catch { /* no storage */ }
  const day = own ? own === "day" : lightDevice.matches;
  document.documentElement.dataset.look = day ? "day" : "night";
  document.querySelector("meta[name=theme-color]").content = day ? "#eef3f1" : "#04141a";      // the phone's own bar at the top
}
applyLook();
lightDevice.addEventListener("change", applyLook);   // the phone turns dark in the evening: so does the page
