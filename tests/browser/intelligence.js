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
  await main.getByText("Refresh failed · showing previous evidence · 12 run records",{exact:true}).waitFor();
  check(await main.locator(".visual-kpi").count()>0,"Same-scope refresh discarded previously marked evidence");
  await main.getByLabel("Period",{exact:true}).selectOption("90");
  await main.getByText("Local project ledger · 13 run records",{exact:true}).waitFor();
  await main.getByLabel("Period",{exact:true}).selectOption("7");
  await main.getByText("Could not load project evidence. Check the connection and refresh.",{exact:true}).waitFor();
  check(await main.locator(".visual-kpi").count()===0,"Different period displayed stale evidence");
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
  for (const name of ["Hardware", "Fallback", "Learning"]) {
    await button(name).click();
    const visible = main.locator("[data-decision-simulator]:visible");
    check(await visible.count() === 1 && await visible.getAttribute("data-decision-simulator") === name.toLowerCase(),
      "Changing the simulation did not isolate " + name);
  }
  const results = learning.locator("[data-decision-results=learning]");
  const before = await results.innerText();
  await learning.locator('input[type="number"][data-decision-assumption="experimentCost"]').fill("0");
  check(before !== await results.innerText(),"Simulator did not recalculate");
  await page.goBack();
  await main.getByRole("table",{name:"Imported alternatives"}).waitFor();
  await page.goForward();
  await learning.waitFor();
  check(await learning.locator('input[type="number"][data-decision-assumption="experimentCost"]').inputValue()==="0",
    "Simulator assumptions disappeared across browser history");
  await button("Decision center").click();
  await main.getByRole("table",{name:"Imported alternatives"}).waitFor();
  await shell.project("default");
  await button("Decision center").click();
  check(await main.getByRole("table",{name:"Imported alternatives"}).count()===0,
    "Imported evidence leaked into a different project");
  await shell.project("fixture-visual");
  await button("Decision center").click();
  await main.getByRole("table",{name:"Imported alternatives"}).waitFor();
  await button("Clear comparison").click();
  check(await main.getByRole("table",{name:"Imported alternatives"}).count()===0,"Clear did not remove imported evidence");
  await button("Overview").click();
  await main.getByText("Local project ledger · 12 run records",{exact:true}).waitFor();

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
  await main.locator('[data-decision-simulator=learning] input[type="number"][data-decision-assumption="experimentCost"]').fill("100");
  await page.evaluate(()=>{document.activeElement?.blur();window.scrollTo(0,0);});
  if (FIXTURE_INTELLIGENCE_MOBILE_SCREENSHOT) {
    await page.screenshot({path:FIXTURE_INTELLIGENCE_MOBILE_SCREENSHOT,animations:"disabled",style:".skip-link{visibility:hidden}"});
  }

  await button("מרכז החלטות").click();
  await main.getByLabel("קובץ השוואה JSON",{exact:true}).setInputFiles({
    name:"private-comparison.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(data)),
  });
  await main.getByRole("table",{name:"חלופות מיובאות"}).waitFor();
  check(new URL(page.url()).searchParams.get("relay-tab")==="decision","Selected view is missing from the URL");
  check(!await page.evaluate(()=>JSON.stringify([Object.entries(localStorage),Object.entries(sessionStorage)])
    .includes("public-fixture")),"Imported comparison leaked into browser storage");
  const deepLink = page.url();
  await shell.account("יציאה");
  await page.goto(deepLink);
  await page.getByLabel("מפתח גישה",{exact:true}).fill(FIXTURE_OPERATOR_KEY);
  await button("כניסה לסביבת העבודה").click();
  await main.getByLabel("קובץ השוואה JSON",{exact:true}).waitFor();
  check(await main.getByRole("table",{name:"חלופות מיובאות"}).count()===0,
    "Signing out did not remove the imported evidence");
  await shell.account("יציאה");
  await page.goto(deepLink);
  await page.getByLabel("מפתח גישה",{exact:true}).fill(FIXTURE_VIEWER_KEY);
  await button("כניסה לסביבת העבודה").click();
  await page.getByText("התצוגה אינה זמינה להרשאה הנוכחית.",{exact:true}).waitFor();
  check(await main.getByLabel("קובץ השוואה JSON",{exact:true}).count()===0,
    "Viewer navigated to a restricted destination");
  check(errors.length===0,"Uncaught browser errors");
  return "RELAY_INTELLIGENCE_BROWSER_PASS";
}
