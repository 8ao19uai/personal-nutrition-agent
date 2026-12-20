// 可选的浏览器测速，不进入发布包。仅打开页面，不提交文字、图片或模型请求。
// 依赖 Chrome 和 playwright-core。运行 node deploy/measure.cjs 会访问线上访客版，依次测量三组首次访问与回访。
const { chromium } = require("playwright-core");

async function measure(context, url, phase) {
    const page = await context.newPage();
    let sockets = 0;
    page.on("websocket", () => sockets++);
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 40000 });
    await page.getByText("用餐描述", { exact: true }).first().waitFor({ state: "visible", timeout: 30000 });
    const visibleMs = await page.evaluate(() => Math.round(performance.now()));
    // 额外观察延迟加载的文件，这段等待不计入输入区出现时间。
    await page.waitForTimeout(600);
    const stats = await page.evaluate(() => {
        const files = performance.getEntriesByType("resource")
            .filter(e => e.name.startsWith(location.origin + "/static/"));
        return {
            assets: files.length,
            cached: files.filter(e => e.transferSize === 0).length,
            bytes: files.reduce((sum, e) => sum + e.transferSize, 0),
            firstByteMs: Math.round(performance.getEntriesByType("navigation")[0].responseStart),
        };
    });
    console.log(JSON.stringify({ phase, visibleMs, sockets, ...stats }));
    await page.close();
}

async function main() {
    const browser = await chromium.launch({
        executablePath: process.env.CHROME_PATH || "/usr/bin/google-chrome",
        chromiumSandbox: true,
    });
    try {
        for (let i = 1; i <= 3; i++) {
            const context = await browser.newContext({
                viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true,
            });
            await measure(context, "https://yican.fit/", i + "-cold");
            await measure(context, "https://yican.fit/", i + "-warm");
            await context.close();
        }
    } finally {
        await browser.close();
    }
}

main().catch(error => {
    console.error(error.message);
    process.exitCode = 1;
});
