"""Optional browser acceptance test against an already running, local, isolated instance."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:3100")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chrome", default=os.getenv("CHROME_BIN"))
    args = parser.parse_args()
    base = args.url.rstrip("/")
    if urlsplit(base).hostname not in ("127.0.0.1", "localhost", "::1"):
        parser.error("use an isolated local test instance")
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    errors, log = [], {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chrome or None, headless=True)
        page = browser.new_page(viewport={"width": 1920, "height": 1080}, locale="zh-CN", reduced_motion="reduce")
        page.set_default_timeout(12000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("response", lambda r: errors.append(f"{urlsplit(r.url).path}: {r.status}") if r.status >= 400 else None)
        page.on("console", lambda m: errors.append(m.text[:180]) if m.type=="error" else None)
        timings = []
        def record(response):
            path = urlsplit(response.url).path
            value = response.headers.get("x-response-time-ms")
            if path.startswith("/api/") and value:
                timings.append({"path": path, "method":response.request.method, "server_ms":float(value)})
        page.on("response", record)
        start = time.perf_counter()
        # Exercise the same dashboard document used inside the React shell.
        page.goto(base + "/static/standalone.html?model=2x2", wait_until="domcontentloaded")
        def tab(key):
            page.locator('#main-nav button[data-tab="'+key+'"]').click()
            expect(page.locator("#tab-"+key)).to_be_visible()
        def shot(name, element=None):
            page.wait_for_timeout(850)
            if element:
                box=page.locator(element)
                box.scroll_into_view_if_needed()
                page.wait_for_timeout(250)
                box.screenshot(path=out/(name+".png"), animations="disabled")
            else:
                page.screenshot(path=out/(name+".png"), animations="disabled")
        try:
            expect(page.locator("#kpi-regime-label")).not_to_have_text("--")
            expect(page.locator(".alloc-weight-num").first).to_be_visible()
            log["first_visible_ms"] = round((time.perf_counter()-start)*1000,1)
            shot("overview")
            for mode in ("2x2","gmm"):
                if mode == "gmm":
                    page.locator("#engine-dd-btn").click()
                    page.locator('#engine-dd [data-val="gmm"]').click()
                    expect(page.locator("#tape-secondary-title")).to_contain_text("2×2")
                    expect(page.locator("#exec-export-csv-btn")).to_have_attribute("href", re.compile("model=gmm"))
                a=page.request.get(base+"/api/v1/regimes/allocation-advice?model="+mode).json()
                lookup = a["allocation_reference"]["sandbox_weights_pct"]
                name1=page.locator("#kpi-regime-label").inner_text()
                name2=page.locator("#tape-gmm-label").inner_text()
                assert name1 != name2 and name2!="--"
                if mode=="gmm":
                    shot("gmm_overview")
                page.get_by_role("button",name="固定权重试算",exact=True).click()
                expect(page.locator("#bt-metrics-summary")).to_contain_text("全样本年化")
                expect(page.locator(".single-model-tag")).to_contain_text("当前状态")
                assets=["沪深300","标普500","COMEX黄金","中债10Y","美债10Y"]
                for k in range(4):
                    for j,asset in enumerate(assets):
                        assert float(page.locator(f"#btw-{k}-{j}").input_value())==lookup[str(k)][asset]
                tab("cockpit")
                page.get_by_role("button",name="动态回放",exact=True).click()
                expect(page.locator("#bt-metrics-summary")).to_contain_text("最新信号目标")
                expect(page.locator("#bt-fixed-matrix")).not_to_be_visible()
                for row in a["allocation_reference"]["items"]:
                    assert f'{row["asset"]} {row["target_pct"]:g}%' in page.locator("#bt-metrics-summary").inner_text()
                shot(mode+"_dynamic","#regime-sandbox-card")
                page.locator("#bt-bps-slider").focus()
                page.keyboard.press("End")
                expect(page.locator("#bt-metrics-summary")).to_contain_text("单边 50 bps")
                page.get_by_role("button",name="固定情景",exact=True).click()
                expect(page.locator("#bt-fixed-matrix")).to_be_visible()
                expect(page.locator("#bt-metrics-summary")).to_contain_text("全样本年化")
                tab("alerts")
                expect(page.locator("#alert-workbench-body tr").first).to_be_visible()
                page.locator("#alert-workbench-body tr td").first.click()
                expect(page.locator("#tm-body-content")).to_contain_text("宏观象限")
                page.locator("#tm-drawer button",has_text="关闭").first.click()
                expect(page.locator("#state-window-note")).to_contain_text("可评价至")
                if not page.locator("#alerts-audit-details").get_attribute("open") == "":
                    page.locator("#alerts-audit-details > summary").click()
                expect(page.locator("#state-alert-evidence")).to_contain_text("连续信号段")
                shot(mode+"_alerts", "#alerts-audit-details .card:has(#state-alert-evidence)")
                log[mode]={"primary":name1,"secondary":name2,"weights_verified":20,
                           "window":page.locator("#state-window-note").inner_text()}
                tab("cockpit")
            page.locator("#cockpit-alerts-body tr").first.click()
            expect(page.locator("#tm-body-content")).to_contain_text("宏观象限")
            date=page.locator("#tm-date-input")
            date.fill("2026-12-04")
            date.press("Tab")
            expect(page.locator("#tm-body-content")).to_contain_text("晚于正式样本截止日")
            expect(date).to_have_value("2026-12-04")
            shot("date_alignment")
            page.locator("#tm-drawer button",has_text="关闭").first.click()
            tab("datahub")
            shot("datahub")
            tab("features")
            shot("features")
            tab("governance")
            expect(page.locator("#gov-kpi-files")).to_have_text("77 项")
            expect(page.locator("#gov-file-note")).to_contain_text("47 份原始文件")
            expect(page.locator("#gov-timeliness")).to_contain_text("4/5 类（80%）")
            expect(page.locator("#gov-timeliness")).to_contain_text("滞后 6 天")
            log.update(audit=page.locator("#gov-timeliness").inner_text())
            expect(page.locator("#release-brief")).to_contain_text("个融合信号")
            shot("governance")
            tab("alerts")
            shot("alerts")
            tab("governance")
            with page.expect_popup() as monitor:
                page.locator("#open-runtime-monitor").click()
            dashboard = monitor.value
            dashboard.on("pageerror", lambda err: errors.append(str(err)))
            expect(dashboard.locator("#aligned")).to_have_text("版本一致")
            expect(dashboard.locator("#audit")).to_contain_text("1,733,495")
            dashboard.locator("#pause").click()
            expect(dashboard.locator("#frequency")).to_contain_text("已暂停")
            dashboard.locator("#pause").click()
            dashboard.locator("#refresh").click()
            expect(dashboard.locator("#refresh")).to_be_enabled()
            expect(dashboard.locator("#error")).to_be_hidden()
            expect(dashboard.locator("#audit")).to_contain_text("4 / 5 类")
            dashboard.locator("#pause").click()
            expect(dashboard.locator("#frequency")).to_contain_text("已暂停")
            labels = ["requests", "uptime", "p95", "sample", "hits", "hitCount", "errors", "range",
                      "warehouse", "services", "audit", "stream", "mode", "aligned"]
            snap = {name: dashboard.locator("#" + name).inner_text() for name in labels}
            snap["captured"] = dashboard.evaluate("() => lastTime")
            (out/"monitoring-readings.json").write_text(json.dumps(snap,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            dashboard.screenshot(path=out/"monitoring.png", animations="disabled")
            dashboard.set_viewport_size({"width":390,"height":844})
            assert dashboard.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
            dashboard.screenshot(path=out/"monitoring_mobile.png", full_page=True)
            dashboard.close()
            # Verify the warning branch with an injected stale header and clear it on recovery.
            def stale(route):
                response=route.fetch()
                route.fulfill(response=response,headers={**response.headers,"x-snapshot-age":"127"})
            tab("cockpit")
            page.route("**/api/v1/regimes/current*", stale)
            page.reload()
            expect(page.locator("#snapshot-warning")).to_contain_text("127 秒前")
            page.unroute("**/api/v1/regimes/current*",stale)
            page.reload()
            tab("cockpit")
            expect(page.locator(".alloc-weight-num").first).to_be_visible()
            expect(page.locator("#snapshot-warning")).to_be_hidden()
            log.update(stale_header_warning="injected then cleared")
            log.update(modules=6, beyond_sample="2026-12-04", errors=errors)
            assert not errors,errors
        except Exception:
            page.screenshot(path=out/"failed.png")
            print("Page errors",errors[:6], flush=True)
            raise
        finally:
            (out/"ui-timings.json").write_text(json.dumps(timings,indent=2),encoding="utf-8")
            (out/"ui-check.json").write_text(json.dumps(log,ensure_ascii=False,indent=2),encoding="utf-8")
            browser.close()
    print("Verified both models, 40 weights, dynamic fees, date alignment and all six tabs")


if __name__ == "__main__":
    main()
