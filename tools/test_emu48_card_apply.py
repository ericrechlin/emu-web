#!/usr/bin/env python3
"""Exercise consecutive threaded card changes and saves in one browser task."""
import argparse

from playwright.sync_api import sync_playwright
from browser_helpers import finish_memory_recovery


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="URL of the Emu Web site under test")
    parser.add_argument("--model", choices=("S", "G"), required=True)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(f"{args.base}?emu=emu48&model=48{args.model}X&build=threads&sessions=off")
        page.wait_for_function(
            "model => window.__emuwebReady && !COOP && C.model() === model && C.docAvail()",
            arg=args.model,
        )
        assert not page.evaluate("rplStackInitialized(currentModel.model)")
        assert page.evaluate("Mod._emuGetSpeed()") == 1
        finish_memory_recovery(page)
        # Schedule the burst so the test runner can enforce a deadline even
        # if a synchronous WASM call stalls the renderer.
        page.evaluate("""() => {
            window.cardApplyResult = null;
            const image = saveCardFile('apply-test.bin', new Uint8Array(128 * 2048));
            setTimeout(() => {
                try {
                    // Use the two card operations and state save called by
                    // Apply. Repeating within one task puts pressure on the
                    // pthread pool before it can recycle exited workers.
                    for (let i = 0; i < 16; i++) {
                        const inserted = i % 2;
                        const p1 = cc('emuSetPort1', 'number', ['number', 'number', 'string'],
                                      [inserted, 0, '']);
                        const p2 = cc('emuSetPort2', 'number', ['string', 'number'],
                                      [inserted ? image : '', 0]);
                        const saved = C.fileSaveAs('/tmp/card-apply.e48');
                        const {port1, port2} = cardsInfo();
                        if (p1 !== 1 || p2 !== 1 || saved !== 1 || port1.plugged !== inserted ||
                            port1.write || port2.write || Boolean(port2.file) !== Boolean(inserted))
                            throw new Error('Unexpected card state at iteration ' + i);
                    }
                    window.cardApplyResult = 'done';
                } catch (error) {
                    window.cardApplyResult = String(error);
                }
            }, 0);
        }""")
        page.wait_for_function("window.cardApplyResult !== null", timeout=10000)
        assert page.evaluate("cardApplyResult") == "done", page.evaluate("cardApplyResult")
        print(f"PASS HP48{args.model}X (threads): 16 consecutive protected-card changes and state saves")
        if args.model == "G":
            # Alternate two 4 MiB cards. Each uncompressed mapping occupies
            # 8 MiB. After warm-up switching must reuse that space.
            sizes = page.evaluate("""() => {
                const paths = ['left.bin', 'right.bin'].map((name, index) => {
                    const bytes = new Uint8Array(4096 * 2048);
                    bytes[0] = index;
                    return saveCardFile(name, bytes);
                });
                const sizes = [];
                for (let i = 0; i < 14; ++i) {
                    const path = paths[i % 2];
                    const ok = cc('emuSetPort2', 'number', ['string', 'number'], [path, 0]);
                    if (!ok || cardsInfo().port2.file !== path) throw Error('Card change ' + i);
                    sizes.push(Mod.HEAPU8.buffer.byteLength);
                }
                return sizes;
            }""")
            print("Port 2 heap sizes:", sizes, flush=True)
            assert sizes[-1] == sizes[3], "Wasm heap kept growing when changing cards"
            print("PASS HP48GX reuses memory when switching 4 MiB cards")


if __name__ == "__main__":
    main()
