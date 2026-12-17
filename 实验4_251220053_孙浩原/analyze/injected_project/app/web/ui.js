"use strict";

const screen = document.querySelector("#screen");
const account = document.querySelector("#account");
const notice = document.querySelector("#message");
const states = {draft:"草稿", pending:"待审核", approved:"已审核", rejected:"已驳回", void:"已作废"};
const roles = {owner:"所有者", writer:"普通成员", reader:"只读成员"};
let user;
let book;
let body;
let filters = {};
let page = 1;
let tab;
let statisticsMonth = today().slice(0, 7);
const settlementKeys = new Map();

function today() {
  const d = new Date();
  return [d.getFullYear(), String(d.getMonth()+1).padStart(2,"0"),
    String(d.getDate()).padStart(2,"0")].join("-");
}

function node(tag, text, cls) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (cls) element.className = cls;
  return element;
}

function note(text) {
  notice.textContent = text;
}

function button(text, action, secondary = false) {
  const btn = node("button", text, secondary ? "secondary" : "");
  btn.type = "button";
  btn.onclick = async () => {
    btn.disabled = true;
    note("");
    try {
      await action();
    } catch (error) {
      note(error.message);
    } finally {
      btn.disabled = false;
    }
  };
  return btn;
}

function panel(parent, title) {
  const area = node("article");
  if (title) area.append(node("h2", title));
  parent.append(area);
  return area;
}

function group(parent, cls = "actions") {
  const row = node("div", undefined, cls);
  parent.append(row);
  return row;
}

function field(parent, title, input) {
  const name = node("label", title);
  name.append(input);
  parent.append(name);
  return input;
}

function input(parent, title, type = "text", value = "") {
  const element = node("input");
  element.type = type;
  element.value = value;
  return field(parent, title, element);
}

function select(parent, title, options, value) {
  const element = node("select");
  for (const [id, name] of options) {
    const item = node("option", name);
    item.value = id;
    element.append(item);
  }
  if (value !== undefined) element.value = value;
  return field(parent, title, element);
}

function yuan(cents) {
  return "¥" + (cents / 100).toFixed(2);
}

function memberName(id) {
  return book.members.find(m => m.id === id)?.email || String(id);
}

function timestamp(value) {
  return new Date(value * 1000).toLocaleString("zh-CN");
}

async function api(route, payload = {}) {
  const response = await fetch("/api/" + route, {
    method:"POST",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify(payload)
  });
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error || "请求失败");
    error.status = response.status;
    throw error;
  }
  return result;
}

function call(route, data = {}) {
  return api(route, {...data, book:book.id});
}

function loginPage() {
  user = book = null;
  account.replaceChildren();
  screen.replaceChildren(node("h1", "我的账本"));
  const area = panel(screen, "登录或注册");
  const form = node("form");
  area.append(form);
  const email = input(form, "邮箱", "email");
  const password = input(form, "密码（注册至少 8 位）", "password");
  email.required = password.required = true;
  const submit = node("button", "登录");
  form.append(submit);
  form.onsubmit = async event => {
    event.preventDefault();
    try {
      await api("login", {email:email.value, password:password.value});
      await home();
    } catch (error) { note(error.message); }
  };
  form.append(button("注册并登录", async () => {
    await api("register", {email:email.value, password:password.value});
    await home();
  }, true));
}

async function home() {
  const data = await api("home");
  user = data.user;
  book = null;
  account.replaceChildren(node("span", user.email), button("退出登录", async () => {
    await api("logout");
    loginPage();
  }, true));
  screen.replaceChildren(node("h1", "我的账本"));
  const books = panel(screen, "已加入");
  if (data.admin) screen.append(button("平台工单",supportInbox,true));
  if (!data.books.length) books.append(node("p","还没有账本，可以在下方创建或接受邀请。"));
  for (const b of data.books) {
    const row = group(books);
    row.append(node("p", b.name + " · " + roles[b.role]));
    if (!b.delete_after) {
      row.append(button("打开", () => openBook(b.id)));
    } else if (b.role === "owner") {
      row.append(button("恢复账本", async () => {
        await api("restore", {book:b.id});
        await home();
      }));
    } else row.append(node("span","已解散"));
  }
  const forms = group(screen, "grid");
  const create = panel(forms, "创建账本");
  const name = input(create, "名称");
  create.append(button("创建", async () => {
    const result = await api("create-book", {name:name.value});
    await openBook(result.id);
  }));
  const invitation = panel(forms, "加入账本");
  const token = input(invitation, "邀请码", "text", new URLSearchParams(location.hash.slice(1)).get("invite") || "");
  invitation.append(button("查看邀请", async () => {
    const data = {token:token.value};
    const info = await api("preview-invite", data);
    if (!confirm("确认加入「" + info.name + "」？")) return;
    const joined = await api("join", data);
    history.replaceState(null,"",location.pathname);
    await openBook(joined.id);
  }));
}

async function openBook(id, view = "entries") {
  if (!book || book.id !== id) {
    filters = {};
    page = 1;
  }
  book = await api("book", {book:id});
  tab = view;
  screen.replaceChildren(button("返回我的账本", home, true), node("h1",book.name));
  screen.append(node("p", roles[book.role] + " · " + book.members.filter(m => !m.exited).length + " 位有效成员","meta"));
  const nav = node("nav");
  screen.append(nav);
  const sections = [
    ["entries","收支明细"],["new","记一笔"],["statistics","统计与预算"],
    ["settle","结算"],["members","成员与设置"],["logs","操作日志"]
  ];
  for (const [key, name] of sections) {
    if (key === "new" && book.role === "reader") continue;
    nav.append(button(name, () => openBook(id,key), key !== view));
  }
  body = node("section");
  screen.append(body);
  const views = {entries:listEntries, new:() => editor(), statistics:stats,
    settle:settlements, members:settings, logs:() => logPage(1)};
  await views[view]();
}

function people(onlyActive = false) {
  return book.members.filter(m => !onlyActive || !m.exited).map(m => [m.id,m.email]);
}

function categories(onlyActive = false) {
  return book.categories.filter(c => !onlyActive || c.enabled).map(c => [c.id,c.name]);
}

async function listEntries() {
  const result = await call("search", {...filters,page});
  body.replaceChildren();
  const box = panel(body,"查询记录");
  const grid = group(box,"grid");
  const fields = {};
  for (const [key,title,type] of [
    ["start","起始日期","date"],["end","截止日期","date"],
    ["minimum","最低金额（元）","text"],["maximum","最高金额（元）","text"]
  ]) fields[key] = input(grid,title,type,filters[key] || "");
  for (const [key,title,options] of [
    ["category","类别",categories()],["payer","收付款人",people()],
    ["author","记录人",people()],["state","状态",Object.entries(states)]
  ]) fields[key] = select(grid,title,[["","全部"],...options],filters[key] || "");
  box.append(button("查询", async () => {
    filters = Object.fromEntries(Object.entries(fields).map(([key,el]) => [key,el.value]));
    page = 1;
    await listEntries();
  }));
  for (const item of result.items) renderEntry(item);
  const pages = group(body);
  pages.append(node("span","共 " + result.total + " 条 · 第 " + page + " 页"));
  if (page > 1) pages.append(button("上一页",() => {page--; return listEntries();},true));
  if (page * result.size < result.total) pages.append(button("下一页",() => {page++; return listEntries();},true));
}

function renderEntry(item) {
  const area = panel(body, item.category_name + " · " + states[item.state]);
  area.append(node("div",(item.kind === "income" ? "收入 " : "支出 ") + yuan(item.amount),"amount"));
  area.append(node("p",item.day + " · " + item.payer_email + " · #" + item.id,"meta"));
  if (item.note) area.append(node("p",item.note));
  if (item.reason) area.append(node("p","原因：" + item.reason));
  if (item.source) area.append(node("p","更正来源：#" + item.source));
  const actions = group(area);
  actions.append(button("分摊详情",async () => {
    const full = await call("entry",{entry:item.id});
    alert(full.shares.map(s => memberName(s.user) + "　" + yuan(s.cents)).join("\n"));
  },true));
  actions.append(button("反馈此记录",async () => {
    const description = prompt("请说明与本条记录有关的问题");
    if (!description) return;
    const result = await call("ticket",{entry:item.id,description});
    note("已创建工单 #" + result.id);
  },true));
  if (book.role === "reader") return;
  const mine = item.author === user.id;
  const owner = book.role === "owner";
  if (mine && ["draft","rejected"].includes(item.state)) {
    actions.append(button("编辑",async () => editor(await call("entry",{entry:item.id}))));
    stateButton("提交","submit");
  }
  if (mine && item.state === "draft") stateButton("删除草稿","delete");
  if (mine && item.state === "pending") stateButton("撤回","withdraw");
  if (owner && item.state === "pending") {
    stateButton("通过","approve");
    stateButton("驳回","reject");
  }
  if (owner && item.state === "approved") stateButton("作废","void");
  if (item.state === "void") {
    actions.append(button("创建更正记录", async () => editor(await call("entry",{entry:item.id}), true)));
  }
  function stateButton(title,action) {
    const key = crypto.randomUUID();
    actions.append(button(title,async () => {
      let reason = "";
      if (["reject","void"].includes(action)) {
        reason = prompt("请填写" + title + "原因");
        if (reason === null) return;
      } else if (action === "delete" && !confirm("确认删除此草稿？")) return;
      await call("transition",{entry:item.id,version:item.version,action,reason,key});
      await listEntries();
      note("已" + title);
    },true));
  }
}
