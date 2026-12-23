// SPDX-License-Identifier: GPL-2.0-or-later
// Unpack the calculator's scripts and run them in order.
(async () => {
  "use strict";
  try {
    if (typeof DecompressionStream !== "function")
      throw new Error("This browser can’t unpack this calculator. " +
        "Open this page in a current version of Chrome, Edge, Firefox or Safari.");
    const { files } = JSON.parse(document.getElementById("payload").textContent);
    const sources = await Promise.all(["engine", "page", "app"].map(name => {
      const packed = Uint8Array.from(atob(files[`scripts/${name}.js`]), c => c.charCodeAt(0));
      return new Response(new Blob([packed]).stream()
        .pipeThrough(new DecompressionStream("gzip"))).text();
    }));
    for (const source of sources) {
      const script = document.createElement("script");
      script.textContent = source;
      document.body.append(script);
    }
  } catch (error) {
    // The calculator cannot start. Keep the message and About usable.
    faceFailed(error.message, null);
    document.getElementById("about-link").onclick = () => document.getElementById("about").showModal();
  }
})();
