// SPDX-License-Identifier: GPL-2.0-or-later
// License texts are stored once, compressed, and unpacked when first opened.
(() => {
  "use strict";
  let files;
  async function show(section) {
    const message = document.createElement("p");
    message.className = "notice-message";
    message.textContent = "Unpacking…";
    section.querySelector(".notice-message")?.remove();
    section.append(message);
    try {
      if (typeof DecompressionStream !== "function") {
        message.textContent = "This browser can’t unpack the license texts. " +
          "Open this page in a current version of Chrome, Edge, Firefox or Safari.";
        return;
      }
      files ??= JSON.parse(section.ownerDocument.getElementById("payload").textContent).files;
      const packed = Uint8Array.from(atob(files["notices/" + section.dataset.stored]), c => c.charCodeAt(0));
      const data = new Uint8Array(await new Response(
        new Blob([packed]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer());
      const text = document.createElement("pre"), code = document.createElement("code");
      code.textContent = new TextDecoder("utf-8", { ignoreBOM: true }).decode(data);
      text.append(code);
      message.replaceWith(text);
    } catch (error) {
      message.textContent = `This license text could not be unpacked: ${error.message}`;
      delete section.dataset.shown;
    }
  }
  for (const section of document.querySelectorAll("#about details[data-notice]"))
    section.addEventListener("toggle", () => {
      if (!section.open || section.dataset.shown) return;
      section.dataset.shown = "1";
      show(section);
    });
})();
