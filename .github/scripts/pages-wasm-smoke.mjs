import { createHash } from "node:crypto";

export async function inspectWasmHosting(browser, device, { url, expectedDigest, screenshot }) {
  if (!/^[a-f0-9]{64}$/.test(expectedDigest)) throw new Error("缺少已验证的 WASM SHA-256");
  const context = await browser.newContext({ ...device });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(String(error)));
  page.on("console", message => {
    if (message.type() !== "error") return;
    const text = message.text();
    if (!(text.includes("googletagmanager.com/gtag/js") && text.includes("Content Security Policy"))) {
      errors.push(text);
    }
  });
  try {
    const pageUrl = new URL(url);
    const wasmUrl = new URL("./public/oreki-core.wasm", pageUrl);
    const download = page.waitForResponse(response => response.url() === wasmUrl.href, { timeout: 30000 });
    // 即使导航先失败，也要消费这个等待器的拒绝，避免掩盖导航错误。
    download.catch(() => {});
    const response = await page.goto(pageUrl.href, { waitUntil: "domcontentloaded", timeout: 60000 });
    if (response?.status() !== 200) throw new Error("WASM 游戏入口不可访问");
    const wasm = await download;
    if (!wasm.ok() || createHash("sha256").update(await wasm.body()).digest("hex") !== expectedDigest) {
      throw new Error("游戏实际请求的 WASM 与已验收制品不一致");
    }
    await page.locator("#ui").waitFor({ state: "visible", timeout: 60000 });
    await page.locator("#loading").waitFor({ state: "hidden", timeout: 60000 });
    await page.waitForFunction(() => {
      const hosting = globalThis.OrekiSmartExecutor?.debugState().hosting;
      return hosting?.backend === "wasm" && hosting.tick >= 1;
    }, null, { timeout: 30000 });
    const before = await page.evaluate(() => globalThis.Currency.antimatter.value.toString());
    await page.waitForFunction(previous => globalThis.Currency.antimatter.value.gt(new globalThis.Decimal(previous)),
      before, { timeout: 30000 });
    await page.locator("#ui button").first().click({ timeout: 10000 });
    if (errors.length) throw new Error("WASM 浏览器错误：" + errors.join(" | "));
    await page.screenshot({ path: screenshot, fullPage: false });
  } catch (error) {
    await page.screenshot({ path: screenshot.replace(/\.png$/, "-failure.png"), fullPage: false }).catch(() => {});
    throw error;
  } finally {
    await context.close();
  }
}
