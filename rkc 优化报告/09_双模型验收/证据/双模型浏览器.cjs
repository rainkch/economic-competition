const {chromium}=require(process.argv[2]);
(async()=>{const browser=await chromium.launch({executablePath:"C:/Program Files/Google/Chrome/Application/chrome.exe",headless:true});
try{const page=await browser.newPage();const errors=[];page.on("pageerror",e=>errors.push(e.message));
await page.goto(process.argv[3]);const rows=[];
for(const mode of ["2x2","gmm","2x2"]){
 if(await page.locator("#engine-mode").inputValue()!==mode){await Promise.all([page.waitForNavigation(),page.locator("#engine-mode").selectOption(mode)])}
 await page.waitForFunction(()=>document.querySelector("#kpi-regime-label")?.innerText!=="--");
 const state=await page.locator("#kpi-regime-label").innerText();
 await page.locator('[data-tab="regime"]').click(); await page.waitForFunction(()=>document.querySelector("#whatif-result")?.innerText.includes("推演主状态"));
 if(mode==="2x2"){await page.locator("#growth-axis").fill("-2");await page.locator("#inflation-axis").fill("2");await page.waitForFunction(()=>document.querySelector("#whatif-result").innerText.includes("推演主状态：滞胀"));}
 const sim=await page.locator("#whatif-result").innerText();
 await page.locator('[data-tab="alerts"]').click();await page.waitForFunction(()=>document.querySelector("#state-alert-evidence")?.innerText.includes("lift"));
 const rules=await page.locator("#rules-body").innerText();
 if(!rules.includes(mode==="2x2"?"R_QUADRANT_STAGFLATION":"R_REGIME_RISK_OFF"))throw Error("rules model");
 await page.locator('[data-tab="features"]').click();
 const label=mode==="2x2"?"滞胀":"通胀/紧缩压力期";
 await page.waitForFunction(label=>window._corrData?.by_regime?.regime_2?.length===9 && document.querySelector('#corr-regime-select option[value="regime_2"]').textContent===label,label);
 await page.locator("#corr-regime-select").selectOption("regime_2");
 rows.push({mode,state,correlation:label,sim:sim.split("\n")[0]});
}
if(errors.length)throw Error(errors.join("|"));console.log(JSON.stringify({rows,errors}));
}finally{await browser.close()}})().catch(e=>{console.error(e);process.exitCode=1})
