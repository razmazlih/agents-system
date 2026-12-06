async page => {
  const shell = (BROWSER_SHELL)(page);
  const button = name => page.getByRole("button",{name,exact:true});
  const check = (value, detail) => { if (!value) throw Error(detail); };
  const main = page.getByRole("main");
  const errors = [];
  page.on("pageerror",error=>errors.push(error.message));
  await page.evaluate(()=>localStorage.setItem("relay-language","en"));
  await page.reload();
  await page.getByLabel("Access key",{exact:true}).fill(FIXTURE_ROLE_KEY);
  await button("Open workbench").click();
  await shell.navigate("Intelligence center");
  await main.getByText("No runs in this sample",{exact:true}).waitFor();
  await shell.project("fixture-visual");
  await main.getByLabel("Run source",{exact:true}).selectOption("tasks");
  await main.getByText("Local project ledger · 13 run records",{exact:true}).waitFor();
  await main.getByLabel("Period",{exact:true}).selectOption("7");
  await main.getByText("Local project ledger · 12 run records",{exact:true}).waitFor();
  check((await main.locator(".visual-kpis").first().innerText()).includes("7/10"),"Cancelled and interrupted rows changed the denominator");
  check(!(await main.innerText()).includes("\nnull\n"),"A missing optional component rendered as text");
  await main.getByText("View chart data",{exact:true}).click();
  const table = main.getByRole("table",{name:"Completed and failed runs per day"});
  await table.getByRole("button",{name:"Completed",exact:true}).click();
  check(await table.getByRole("columnheader",{name:"Completed"}).getAttribute("aria-sort")==="ascending",
    "Accessible sort state missing");
  await main.getByText("View chart data",{exact:true}).click();

  const path = "**/api/projects/fixture-visual/insights?days=7";
  await page.route(path,route=>route.abort());
  await button("Refresh").click();
  await main.getByText("Could not load project evidence. Check the connection and refresh.",{exact:true}).waitFor();
  check(await main.locator(".visual-kpi").count()===0,"Stale evidence survived a failed refresh");
  await page.unroute(path);
  await button("Refresh").click();
  await main.getByText("Local project ledger · 12 run records",{exact:true}).waitFor();

  const endpoint = new URL("/api/projects/fixture-visual/insights?days=7",page.url()).href;
  check((await page.request.get(endpoint,{headers:{Authorization:"Bearer "+FIXTURE_VIEWER_KEY}})).status()===403,
    "Viewer gained access to operator metrics");
  const other = await page.request.get(new URL("/api/projects/default/insights?days=7",page.url()).href,
    {headers:{Authorization:"Bearer "+FIXTURE_ROLE_KEY}});
  check((await other.json()).tasks.sampled===0,"Another project leaked fixture counts");

  const diagnostic = new URL("/api/projects/fixture-visual/automations/lab-outcomes",page.url()).href;
  let diagnosticsRequested = 0;
  page.on("request",request=>{ if (request.url() === diagnostic) diagnosticsRequested++; });
  check(await main.getByRole("table",{name:"Evidence origins by source"}).count()===0,"Diagnostic rows loaded before disclosure");
  await main.getByText("Open terminal-run evidence",{exact:true}).click();
  const origins = main.getByRole("table",{name:"Evidence origins by source"});
  await origins.getByRole("columnheader",{name:"Simulated (Mock)"}).waitFor();
  check(await origins.getByRole("row").last().getByRole("cell").nth(1).innerText()==="1",
    "Persisted Mock origin was not distinct from unattributed rows");
  check(diagnosticsRequested===1,"Diagnostic route was not loaded on demand");
  check((await page.request.get(diagnostic,{headers:{Authorization:"Bearer "+FIXTURE_OPERATOR_KEY}})).status()===403,
    "The new view widened access to lab observations");
  await main.getByText("Open terminal-run evidence",{exact:true}).click();

  if (FIXTURE_INTELLIGENCE_SCREENSHOT) {
    await page.setViewportSize({width:1440,height:1130});
    await page.emulateMedia({colorScheme:"light"});
    await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo(0,0);});
    await page.screenshot({path:FIXTURE_INTELLIGENCE_SCREENSHOT,animations:"disabled",style:".skip-link{visibility:hidden}"});
  }
  await button("Decision center").click();
  const data = {version:1,evidence:"fixture",reference:"public-fixture",protocol:"shared-v1",grader:"manual-fixture",
    tools:[],taskIds:["case-a"],arms:["Relay fixture","External fixture"].map(name=>({
      name,systemVersion:"fixture-v1",modelVersion:"model-v1",strategy:"direct",budget:{seconds:1,tokens:100,costUSD:0},
      results:[{taskId:"case-a",status:"pass",seconds:0,tokens:0,costUSD:0}],
    }))};
  await main.getByLabel("Comparison JSON",{exact:true}).setInputFiles({
    name:"comparison.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(data)),
  });
  await main.getByRole("table",{name:"Imported alternatives"}).waitFor();
  check((await main.innerText()).includes("A cost recommendation requires recorded outcomes"),"Fixture produced a recommendation");
  await button("Simulators").click();
  const learning = main.locator("[data-decision-simulator=learning]");
  await learning.waitFor();
  const results = learning.locator("[data-decision-results=learning]");
  const before = await results.innerText();
  await learning.locator('input[type="number"][data-decision-assumption="experimentCost"]').fill("0");
  check(before !== await results.innerText(),"Simulator did not recalculate");
  await button("Overview").click();
  await main.getByText("No runs in this sample",{exact:true}).waitFor();

  for (const lang of ["en","he"]) {
    if (lang === "he") await shell.account("עברית");
    const overview = lang==="he" ? "סקירה" : "Overview";
    const tab = lang==="he" ? "סימולטורים" : "Simulators";
    const source = lang==="he" ? "מקור הרצות" : "Run source";
    for (const colorScheme of ["light","dark"]) {
      await page.emulateMedia({colorScheme});
      for (const width of [390,1440]) {
        await page.setViewportSize({width,height:980});
        await page.waitForFunction(({lang,colorScheme})=>document.documentElement.lang===lang &&
          document.documentElement.dataset.theme===colorScheme,{lang,colorScheme});
        await button(overview).click();
        await main.getByLabel(source,{exact:true}).selectOption("tasks");
        await main.locator(".visual-trend").waitFor();
        check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"Intelligence overview layout overflow");
        await button(tab).click();
        check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"Intelligence simulator layout overflow");
      }
    }
  }
  await page.setViewportSize({width:390,height:1510});
  await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo(0,0);});
  if (FIXTURE_INTELLIGENCE_MOBILE_SCREENSHOT) {
    await page.screenshot({path:FIXTURE_INTELLIGENCE_MOBILE_SCREENSHOT,animations:"disabled",style:".skip-link{visibility:hidden}"});
  }
  check(errors.length===0,"Uncaught browser errors");
  return "RELAY_INTELLIGENCE_BROWSER_PASS";
}
