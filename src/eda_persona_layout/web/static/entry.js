"use strict";
// Only boot the workspace the user chose. Panel mode has no provider-store requests.
const classic = new URLSearchParams(location.search).has("classic");
const entry = document.currentScript;
const sheet = document.createElement("link");
sheet.rel = "stylesheet";
sheet.href = classic ? "/style.css" : "/boardfit.css";
sheet.onload = () => { document.body.hidden = false; };
document.head.append(sheet);
if (!classic) {
  document.body.replaceChildren(document.getElementById("bf-ui").content.cloneNode(true));
} else {
  document.getElementById("bf-ui").remove();
}
const script = document.createElement("script");
script.src = classic ? entry.dataset.classic : "/boardfit.js";
if (!classic) script.type = "module";
document.head.append(script);
