"use strict";

function editor(original = null, correction = false) {
  body.replaceChildren();
  const editing = !!original && !correction;
  const draftKey = ["hezhang",user.id,book.id,correction ? "fix" : "entry",original?.id || 0].join("/");
  const savedText = localStorage.getItem(draftKey);
  const saved = savedText ? JSON.parse(savedText) : null;
  const initial = saved || (original ? {
    kind:original.kind, amount:(original.amount/100).toFixed(2), day:original.day,
    category:original.category, payer:original.payer, note:original.note, mode:"custom",
    shares:original.shares.map(s => ({user:s.user,amount:(s.cents/100).toFixed(2)}))
  } : {});
  let key = saved?.key || crypto.randomUUID();
  const area = panel(body, correction ? "更正记录 #" + original.id : editing ? "编辑记录 #" + original.id : "新增收支");
  if (saved) area.append(node("p","已恢复此账号、此账本的浏览器草稿。","meta"));
  const grid = group(area,"grid");
  const kind = select(grid,"方向",[["expense","支出"],["income","收入"]],initial.kind || "expense");
  const amount = input(grid,"金额（元）","text",initial.amount || "");
  amount.inputMode = "decimal";
  const day = input(grid,"发生日期","date",initial.day || today());
  const cat = select(grid,"类别",categories(true),initial.category);
  const payer = select(grid,"收付款人",people(true),initial.payer || user.id);
  const memo = input(area,"备注","text",initial.note || "");
  const mode = select(area,"分摊方式",[["equal","平均分摊"],["custom","按金额分摊"]],initial.mode || "equal");
  const fieldset = node("fieldset");
  fieldset.append(node("legend","参与分摊的成员"));
  area.append(fieldset);
  const shares = [];
  for (const [id,email] of people(true)) {
    const row = node("label",undefined,"share");
    const check = node("input");
    check.type = "checkbox";
    const previous = initial.shares?.find(s => Number(s.user) === id);
    check.checked = initial.shares ? !!previous : true;
    const value = node("input");
    value.inputMode = "decimal";
    value.placeholder = "元";
    value.setAttribute("aria-label",email + " 的分摊金额");
    value.value = previous?.amount || "";
    row.append(check,node("span",email),value);
    fieldset.append(row);
    shares.push({id,check,value});
  }
  function toggle() {
    for (const s of shares) s.value.hidden = mode.value === "equal";
  }
  toggle();
  mode.onchange = toggle;
  function collect() {
    return {
      kind:kind.value,amount:amount.value,day:day.value,category:cat.value,
      payer:payer.value,note:memo.value,mode:mode.value,
      shares:shares.filter(s => s.check.checked).map(s => ({user:s.id,amount:s.value.value})),
      key
    };
  }
  // Regenerate the request key only if the user changes the payload.
  area.addEventListener("input",() => {
    key = crypto.randomUUID();
    localStorage.setItem(draftKey, JSON.stringify({...collect(),baseVersion:saved?.baseVersion || original?.version}));
  });
  async function save(submit) {
    const data = collect();
    const baseVersion = saved?.baseVersion || original?.version;
    localStorage.setItem(draftKey,JSON.stringify({...data,baseVersion}));
    if (editing) {
      await call("edit",{...data,entry:original.id,version:baseVersion});
    } else {
      if (correction) data.source = original.id;
      await call("create",{...data,key:key + (submit ? "/submit" : "/draft"),submit});
    }
    localStorage.removeItem(draftKey);
    page = 1;
    filters = {};
    await openBook(book.id);
    note(editing ? "修改已保存" : submit ? "提交成功" : "已保存到账本草稿");
  }
  const actions = group(area);
  if (!editing) actions.append(button("提交记录",() => save(true)));
  actions.append(button(editing ? "保存修改" : "保存为账本草稿",() => save(false),!editing));
  actions.append(button("暂存到此浏览器",() => {
    localStorage.setItem(draftKey,JSON.stringify({...collect(),baseVersion:saved?.baseVersion || original?.version}));
    note("已暂存，下次打开同一表单时恢复");
  },true));
}

async function stats() {
  const data = await call("statistics",{month:statisticsMonth});
  body.replaceChildren();
  const summary = panel(body,"月度统计");
  const month = input(summary,"统计月份","month",statisticsMonth);
  summary.append(button("查看",async () => {
    if (!month.value) throw new Error("请选择月份");
    statisticsMonth = month.value;
    await stats();
  }));
  summary.append(node("p","本月已审核支出 " + yuan(data.total),"amount"));
  const grid = group(body,"grid");
  function chart(title,items,name) {
    const area = panel(grid,title);
    if (!items.length) area.append(node("p","本月暂无已审核支出"));
    for (const item of items) {
      const percent = data.total ? item.cents / data.total * 100 : 0;
      area.append(node("div",item[name] + " · " + yuan(item.cents) + " · " + percent.toFixed(1) + "%"));
      const bar = node("progress");
      bar.max = 100;
      bar.value = percent;
      bar.setAttribute("aria-label",item[name]);
      area.append(bar);
    }
  }
  chart("分类支出",data.categories,"name");
  chart("成员分摊支出",data.members,"email");
  const area = panel(body,"本月预算");
  for (const b of data.budgets) {
    area.append(node("p",b.name + " · " + yuan(b.spent) + " / " + yuan(b.cents) + " · " + b.status));
  }
  if (!data.budgets.length) area.append(node("p","本月尚未设置预算。"));
  if (book.role === "owner") {
    const cat = select(area,"预算范围",[[0,"总预算"],...categories(true)]);
    const amount = input(area,"预算金额（元）");
    area.append(button("保存预算",async () => {
      await call("budget",{month:statisticsMonth,category:cat.value,amount:amount.value});
      await stats();
    }));
  }
}

async function settlements() {
  body.replaceChildren();
  const area = panel(body,"结算快照");
  if (book.role === "owner") {
    area.append(button("生成本期快照",async () => {
      if (!confirm("确认按当前已审核记录结算？历史快照将保留。")) return;
      const id = book.id;
      const key = settlementKeys.get(id) || crypto.randomUUID();
      settlementKeys.set(id,key);
      await call("settle",{key});
      settlementKeys.delete(id);
      await settlements();
    }));
  }
  const list = await call("snapshots");
  if (!list.length) area.append(node("p","尚无结算快照。"));
  for (const s of list) {
    const item = panel(area,"第 " + s.sequence + " 期");
    item.append(node("p",timestamp(s.created),"meta"));
    const detail = node("div");
    item.append(button("查看分录与转账建议",async () => {
      const snap = await call("snapshot",{id:s.id});
      detail.replaceChildren(node("h3","转账建议"));
      if (!snap.transfers.length) detail.append(node("p","本期无需转账。"));
      for (const t of snap.transfers) {
        detail.append(node("p",memberName(t.sender) + " → " + memberName(t.receiver) + "　" + yuan(t.cents)));
      }
      detail.append(node("h3","相对历史快照的差额"));
      for (const p of snap.postings) {
        detail.append(node("p","#" + p.entry + " v" + p.version + " · " + memberName(p.user) + " · " + yuan(p.delta)));
      }
    },true),detail);
  }
}

async function settings() {
  const owner = book.role === "owner";
  const members = panel(body,"账本成员");
  for (const m of book.members) {
    const row = group(members);
    row.append(node("p",m.email + " · " + roles[m.role] + (m.exited ? " · 已退出" : "")));
    if (!owner || m.exited || m.id === user.id) continue;
    for (const [action,title] of [
      [m.role === "reader" ? "writer" : "reader",m.role === "reader" ? "允许记账" : "设为只读"],
      ["transfer","转让所有权"]
    ]) row.append(button(title,async () => {
      if (!confirm("对 " + m.email + " 执行「" + title + "」？")) return;
      await call("membership",{action,member:m.id});
      await openBook(book.id,"members");
    },true));
  }
  if (!owner) {
    members.append(button("退出本账本", async () => {
      if (!confirm("退出后将无法访问此账本，确认退出？")) return;
      await call("membership",{action:"leave"});
      await home();
    },true));
    return;
  }
  const invites = panel(body,"邀请成员");
  const link = input(invites,"新邀请链接（可复制给同一服务的使用者）");
  link.readOnly = true;
  const listing = node("div");
  async function refresh() {
    listing.replaceChildren();
    for (const invite of await call("invites")) {
      const row = group(listing);
      row.append(node("p","已加入 " + invite.used + "/10 · 到期 " + timestamp(invite.expires)));
      if (!invite.revoked) row.append(button("撤销",async () => {
        await call("revoke",{digest:invite.digest});
        await refresh();
      },true));
      else row.append(node("span","已撤销"));
    }
  }
  invites.append(button("生成七天邀请",async () => {
    const result = await call("invite");
    link.value = location.origin + "/#invite=" + result.token;
    link.select();
    await refresh();
  }),listing);
  await refresh();
  const cats = panel(body,"类别管理");
  const name = input(cats,"新类别名称");
  cats.append(button("添加类别",async () => {
    await call("category",{action:"add",name:name.value});
    await openBook(book.id,"members");
  }));
  for (const c of book.categories) {
    const row = group(cats);
    row.append(node("p",c.name + (c.enabled ? "" : " · 已停用")));
    for (const [action,title] of [[c.enabled ? "disable" : "enable", c.enabled ? "停用" : "启用"],["delete","删除"]]) {
      row.append(button(title, async () => {
        if (action === "delete" && !confirm("确认删除此类别？")) return;
        await call("category",{action,category:c.id});
        await openBook(book.id,"members");
      },true));
    }
  }
  const tickets = panel(body,"工单授权");
  const list = await call("tickets");
  if (!list.length) tickets.append(node("p","尚无工单。"));
  for (const t of list) {
    tickets.append(node("p","#" + t.id + " · 记录 #" + t.entry + " · " + t.description));
    if (!t.closed) tickets.append(button(t.consent ? "撤回查看权限" : "允许管理员查看此条记录",async () => {
      await call("consent",{ticket:t.id,allow:!t.consent});
      await openBook(book.id,"members");
    },true));
  }
  const archive = panel(body,"解散账本");
  archive.append(node("p","解散后 30 天内可在我的账本恢复，逾期清理。"));
  archive.append(button("解散",async () => {
    if (!confirm("确认解散「" + book.name + "」？")) return;
    await call("archive");
    await home();
  },true));
}

async function logPage(n) {
  const logs = await call("logs",{page:n,size:15});
  body.replaceChildren();
  const area = panel(body,"操作日志");
  for (const log of logs) {
    const item = node("details");
    item.append(node("summary",timestamp(log.created) + " · " + log.email + " · " + log.action));
    item.append(node("pre",JSON.stringify({修改前:log.previous,修改后:log.current},null,2)));
    area.append(item);
  }
  if (!logs.length) area.append(node("p","本页没有日志。"));
  if (n > 1) area.append(button("上一页",() => logPage(n-1),true));
  if (logs.length === 15) area.append(button("下一页",() => logPage(n+1),true));
}

async function supportInbox() {
  const tickets = await api("support-inbox");
  screen.replaceChildren(button("返回我的账本",home,true),node("h1","平台工单"));
  if (!tickets.length) screen.append(node("p","尚无工单。"));
  for (const t of tickets) {
    const area = panel(screen,"工单 #" + t.id);
    area.append(node("p",t.description));
    if (t.closed) {
      area.append(node("p","已关闭"));
      continue;
    }
    if (t.consent) area.append(button("查看获授权的记录",async () => {
      const result = await api("support-view",{ticket:t.id});
      area.append(node("pre",JSON.stringify(result,null,2)));
    }));
    else area.append(node("p","等待账本所有者授权"));
    area.append(button("关闭工单",async () => {
      await api("support-close",{ticket:t.id});
      await supportInbox();
    },true));
  }
}

home().catch(error => {
  loginPage();
  if (error.status !== 401) note(error.message);
});
