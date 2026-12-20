const RULES = [
  {
    key: "hub",
    title: "HUB",
    color: "cyan",
    match: u => u.includes("plan_b/pages/index.html") || u.includes("plan_b/pages/workflow.html") || u.includes("github.com/")
  },
  {
    key: "submit",
    title: "SUBMIT NOW",
    color: "red",
    match: u => /jobs\.lever\.co\/.*\/apply/.test(u) || /ashbyhq\.com\/.*\/application/.test(u)
  },
  {
    key: "fellowships",
    title: "FELLOWSHIPS",
    color: "purple",
    match: u => u.includes("matsprogram.org") || u.includes("mail.google.com") || u.includes("mercatus.org") || u.includes("southparkcommons") || u.includes("ashoka.edu.in") || u.includes("modal.com/academics")
  },
  {
    key: "apply_cl",
    title: "APPLY + CL",
    color: "green",
    match: u => !u.endsWith(".pdf") && (u.toLowerCase().includes("/sprinto/") || u.toLowerCase().includes("/noct/"))
  },
  {
    key: "apply",
    title: "APPLY QUEUE",
    color: "yellow",
    match: u => !u.endsWith(".pdf") && (
      u.includes("jobs.lever.co/") || u.includes("jobs.ashbyhq.com/") || u.includes("greenhouse.io/") ||
      u.includes("eqvilent.com/") || u.includes("himalayas.app/companies/")
    )
  },
  {
    key: "pdfs",
    title: "RESUMES & CLs",
    color: "grey",
    match: u => u.toLowerCase().endsWith(".pdf") && u.includes("job-hunting-system")
  },
  {
    key: "profiles",
    title: "PROFILES",
    color: "blue",
    match: u => u.includes("himalayas.app/profile") || u.includes("himalayas.app/jobs") || u.includes("careerswift.ai") || u.includes("linkedin.com")
  }
];

async function groupAll(collapseSecondary = false) {
  const tabs = await chrome.tabs.query({ currentWindow: true });
  const buckets = {};
  RULES.forEach(r => { buckets[r.key] = []; });

  for (const t of tabs) {
    const u = t.url || "";
    const rule = RULES.find(r => r.match(u));
    if (rule) buckets[rule.key].push(t.id);
  }

  let grouped = 0;
  let pos = 0;
  for (const rule of RULES) {
    const ids = buckets[rule.key];
    if (!ids.length) continue;
    await chrome.tabs.move(ids, { index: pos });
    pos += ids.length;
    const gid = await chrome.tabs.group({ tabIds: ids });
    const shouldCollapse = collapseSecondary && (rule.key === "pdfs" || rule.key === "profiles");
    await chrome.tabGroups.update(gid, {
      title: rule.title,
      color: rule.color,
      collapsed: shouldCollapse
    });
    grouped += ids.length;
  }
  document.getElementById("status").textContent = `Grouped ${grouped} tabs into native color-coded groups.`;
}

async function dedupeTabs() {
  const tabs = await chrome.tabs.query({ currentWindow: true });
  const seen = new Set();
  const toClose = [];
  for (const t of tabs) {
    const u = t.url || "";
    if (u === "chrome://newtab/" || u.includes("turbovpn.com") || u.includes("daily.dev/activate")) {
      toClose.push(t.id);
      continue;
    }
    if (seen.has(u)) toClose.push(t.id);
    else seen.add(u);
  }
  if (toClose.length) await chrome.tabs.remove(toClose);
  document.getElementById("status").textContent = `Closed ${toClose.length} duplicate/clutter tab(s).`;
}

document.getElementById("btnGroup").onclick = () => groupAll(false);
document.getElementById("btnCollapsePdf").onclick = () => groupAll(true);
document.getElementById("btnDedupe").onclick = () => dedupeTabs();
