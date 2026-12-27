"""Exercise the React application and its iframe on an isolated local launch."""
import argparse
import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:3100")
    parser.add_argument("--chrome", default=os.getenv("CHROME_BIN"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    if urlsplit(args.url).hostname not in {"localhost", "127.0.0.1", "::1"}:
        parser.error("use an isolated test instance")
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    results = {"visible_ms": [], "errors": [], "viewport": [1920, 1080]}
    errors = results["errors"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chrome or None, headless=True)
        try:
            for i in range(args.rounds):
                context = browser.new_context(viewport={"width":1920,"height":1080},locale="zh-CN",reduced_motion="reduce")
                page = context.new_page()
                page.set_default_timeout(10000)
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.on("response", lambda r: errors.append([urlsplit(r.url).path,r.status]) if r.status>=400 else None)
                start = time.perf_counter()
                page.goto(args.url,wait_until="domcontentloaded")
                frame = page.frame_locator("iframe").first
                expect(frame.locator("#kpi-regime-label")).not_to_have_text("--")
                expect(frame.locator(".alloc-weight-num").first).to_be_visible()
                results["visible_ms"].append(round(1000*(time.perf_counter()-start),1))
                if i < args.rounds-1:
                    context.close()
            def shot(name):
                page.wait_for_timeout(850)
                page.screenshot(path=out/(name+".png"), animations="disabled")
            shot("shell")
            page.get_by_role("button", name="切换状态识别模型").click()
            page.get_by_role("option").filter(has_text="GMM").first.click()
            expect(frame.locator("#kpi-regime-label")).to_contain_text("Risk-On")
            expect(frame.locator("#tape-secondary-title")).to_contain_text("2×2")
            shot("shell_gmm")
            page.get_by_role("button", name="历史截面还原").first.click()
            date=frame.locator("#tm-date-input")
            date.fill("2025-04-11")
            date.press("Tab")
            expect(frame.locator("#tm-body-content")).to_contain_text("2025-04-11")
            frame.locator("#tm-outcome").click()
            expect(frame.locator("#tm-outcome-note")).to_contain_text("未达到跌幅 3%")
            shot("history")
            date.fill("2024-04-02")
            date.press("Tab")
            expect(frame.locator("#tm-body-content")).to_contain_text("2024-04-02")
            frame.locator("#tm-outcome").click()
            expect(frame.locator("#tm-outcome")).to_have_text("事后验证 · 达到阈值")
            shot("history_hit")
            date.fill("2026-04-30")
            date.press("Tab")
            expect(frame.locator("#tm-body-content")).to_contain_text("2026-04-30")
            frame.locator("#tm-outcome").click()
            expect(frame.locator("#tm-outcome-note")).to_contain_text("不可评价")
            frame.locator("#tm-drawer button", has_text="关闭").first.click()
            page.get_by_role("button",name="切换主题").click()
            shot("theme")
            page.get_by_role("button",name="切换主题").click()
            page.get_by_role("button",name="架构与接口").click()
            expect(page.locator("canvas").first).to_be_visible()
            expect(page.locator(".gov-kpi-grid")).to_contain_text("4 / 5 类达标")
            expect(page.locator(".gov-time-grid")).to_contain_text("2026-04-24")
            expect(page.locator(".gov-time-grid")).to_contain_text("滞后 6 天")
            expect(page.locator(".gov-time-grid")).to_contain_text("排期至 2026-05-23")
            shot("inspector")
            page.get_by_role("button",name="执行查询").click()
            expect(page.locator("pre").last).to_contain_text("currentRegime")
            assert '"errors"' not in page.locator("pre").last.inner_text()
            page.get_by_role("button",name="投研工作台").click()
            expect(frame.locator("#kpi-regime-label")).to_contain_text("Risk-On")
            results["checks"]=["production UI","model sync","historical snapshot","theme","ECharts","GraphQL","model retained","calendar availability"]
            assert not errors, errors
        except Exception:
            page.screenshot(path=out/"shell_failed.png", animations="disabled")
            raise
        finally:
            (out/"shell-check.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
            browser.close()
    print(results)


if __name__ == "__main__":
    main()
