// Two people using the real app in real browsers. Needs the API on :8000 in
// test mode (no SMS provider) with its log in API_LOG, and frontend/ on :8080.
//   API_LOG=/tmp/api.log node tests/browser/run.js
const { chromium } = require("playwright");
const fs = require("fs");
const assert = require("assert");
const APP = "http://localhost:8080";
const SHOTS = process.env.SHOTS;
const stamp = Date.now().toString().slice(-7);
let done = 0;

const codeFor = (phone) => {
  const lines = fs.readFileSync(process.env.API_LOG, "utf8").split("\n").filter((l) => l.includes(`ending ${phone.slice(-4)}:`) && /code is \d{6}/.test(l));
  return lines.pop().match(/code is (\d{6})/)[1];
};
const btn = (p, name) => p.getByRole("button", { name, exact: true });
const step = async (name, fn) => { await fn(); done += 1; console.log("ok  ", name); };

async function open(browser, errors, options = {}) {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 800 }, ...options });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("dialog", (d) => d.type() === "prompt" ? d.accept("CT-1") : d.accept());
  await page.goto(APP);
  return page;
}
async function signUp(p, phone, handle) {
  await btn(p, "Place a note").click();
  await p.getByRole("checkbox").check();
  await btn(p, "Continue").click();
  await p.getByLabel("Phone number").fill(phone);
  await btn(p, "Continue").click();
  await p.getByLabel("Handle").fill(handle);
  await p.getByLabel("Date of birth").fill("1991-03-10");
  await p.getByLabel("Password").fill("password-1");
  await btn(p, "Text me the code").click();
  await p.getByLabel("6-digit code").waitFor();
  await p.getByLabel("6-digit code").fill(codeFor(phone));
  await btn(p, "Open the board").click();
  await onBoard(p);
}
const onBoard = (p) => p.getByRole("heading", { name: "Wanted", exact: true }).waitFor();
async function logIn(p, phone, password) {
  await btn(p, "Log in").click();
  await p.getByLabel("Phone number").fill(phone);
  await p.getByLabel("Password").fill(password);
  await btn(p, "Log in").click();
  await onBoard(p);
}
const tab = async (p, name) => {
  const composer = p.locator("#composer-input"); // chats have no bottom bar
  if (await composer.count()) await back(p);
  await p.locator(".tabs").getByRole("button", { name }).click();
};
const card = (p, body) => p.locator(".note", { hasText: body });
async function post(p, body) {
  await tab(p, "Write");
  await p.getByLabel("Wanted:").fill(body);
  await btn(p, "Friends").click();
  await btn(p, "Radio").click();
  await p.getByLabel("Area").fill("Fumba");
  assert.equal(await p.getByLabel("Wanted:").inputValue(), body, "choosing a picture must not wipe the text");
  await btn(p, "Place note").click();
  await card(p, body).waitFor();
}
async function reply(p, body, text) {
  await card(p, body).getByRole("button", { name: /^Reply/ }).click();
  await p.getByLabel("Your message").fill(text);
  await btn(p, "Send").click();
  await p.locator(".msg.me", { hasText: text }).waitFor();
}
async function send(p, text) {
  await p.locator("#composer-input").fill(text);
  await p.locator("#composer-input").press("Enter");
  await p.locator(".msg.me", { hasText: text }).waitFor();
}
const sees = (p, text) => p.locator(".msg.them", { hasText: text }).waitFor({ timeout: 8000 });
async function openChat(p, handle) {
  await tab(p, /^Chats/);
  await p.locator(".chat", { hasText: handle }).first().click();
  await p.locator("#composer-input").waitFor();
}
const back = (p) => btn(p, "Back").click();
const logOut = async (p) => { await tab(p, "You"); await btn(p, "Log out").click(); };
const shot = (p, n) => SHOTS ? p.screenshot({ path: `${SHOTS}/${n}.png` }) : null;

(async () => {
  const browser = await chromium.launch({ channel: "chrome" });
  const errors = [];
  const A = { phone: `+25571${stamp}`, handle: `asha${stamp}` };
  const J = { phone: `+25572${stamp}`, handle: `juma${stamp}` };
  const a = await open(browser, errors);
  const j = await open(browser, errors);
  const POST = `Film photography walk ${stamp}`;

  await step("a link can't change the API address", async () => {
    const x = await open(browser, errors);
    const calls = [];
    x.on("request", (r) => calls.push(r.url()));
    await x.goto(`${APP}/?api=http://localhost:9999`);
    await x.reload();
    assert(!calls.some((u) => u.startsWith("http://localhost:9999")));
    await x.context().close();
  });
  await step("sign up", async () => { await signUp(a, A.phone, A.handle); await signUp(j, J.phone, J.handle); });
  await step("post, and answer it", async () => {
    await post(a, POST);
    await shot(a, "feed");
    await j.reload();
    await reply(j, POST, "Hi, count me in");
    await j.locator(".strip", { hasText: POST }).waitFor();
  });
  await step("author reads and replies, both live", async () => {
    await openChat(a, J.handle);
    await sees(a, "Hi, count me in");
    await send(a, "Great, Saturday?");
    await sees(j, "Great, Saturday?");
    await send(j, "Saturday works");
    await sees(a, "Saturday works");
    await shot(a, "chat");
  });
  await step("reopening a chat doesn't break it", async () => {
    for (let i = 0; i < 3; i++) {
      await back(j); await openChat(j, A.handle);
      await send(j, `after reopening ${i}`); await sees(a, `after reopening ${i}`);
      await a.reload(); await openChat(a, J.handle);
      await sees(a, `after reopening ${i}`);
      await send(a, `reply ${i}`); await sees(j, `reply ${i}`);
    }
    assert.equal(await a.getByText("can't be read").count(), 0);
    assert.equal(await j.getByText("another device").count(), 0);
  });
  await step("messages sent while away arrive in order", async () => {
    await back(a);
    for (const n of ["one", "two", "three"]) await send(j, `offline ${n}`);
    await openChat(a, J.handle);
    for (const n of ["one", "two", "three"]) await sees(a, `offline ${n}`);
  });
  await step("a half-typed message survives an incoming one", async () => {
    await a.locator("#composer-input").fill("half typed");
    await send(j, "interrupting");
    await sees(a, "interrupting");
    assert.equal(await a.locator("#composer-input").inputValue(), "half typed");
    await a.locator("#composer-input").fill("");
  });
  await step("a second account on the same browser shares nothing", async () => {
    await logOut(a);
    const K = { phone: `+25573${stamp}`, handle: `kidawa${stamp}` };
    await signUp(a, K.phone, K.handle);
    const ids = await a.evaluate(() => Object.keys(localStorage).filter((k) => k.endsWith(":identity")).map((k) => localStorage[k]));
    assert.equal(ids.length, 2); assert.notEqual(ids[0], ids[1]);
    await logOut(a);
    await logIn(a, A.phone, "password-1");
    await openChat(a, J.handle);
    await send(a, "back again"); await sees(j, "back again");
    await send(j, "welcome back"); await sees(a, "welcome back");
  });
  await step("moving to a new device, conversation carries on", async () => {
    const a2 = await open(browser, errors);
    await logIn(a2, A.phone, "password-1");
    await openChat(a2, J.handle);
    await send(j, "to your new phone"); await sees(a2, "to your new phone");
    await send(a2, "from my new phone"); await sees(j, "from my new phone");
    await send(j, "all good"); await sees(a2, "all good");
    await a.context().close();
    global.a2 = a2;
  });
  const a2 = global.a2;
  await step("both write their first message at once", async () => {
    const other = `Second post ${stamp}`;
    await post(a2, other);
    await j.reload();
    await reply(j, other, "first from juma");
    // the author opens it, then both lose their session and write together
    await openChat(a2, J.handle);
    await sees(a2, "first from juma");
    for (const p of [a2, j]) await p.evaluate(() => { const k = `${state.activeThread.id}`; localStorage.removeItem(storeKey(`session:${k}`)); });
    await Promise.all([send(a2, "crossing A"), send(j, "crossing J")]);
    await sees(j, "crossing A"); await sees(a2, "crossing J");
    for (let i = 0; i < 2; i++) {
      await send(a2, `settled A${i}`); await sees(j, `settled A${i}`);
      await send(j, `settled J${i}`); await sees(a2, `settled J${i}`);
    }
  });
  await step("the server only ever stored unreadable text", async () => {
    const stored = await j.evaluate(async () => JSON.stringify(await api(`/dm/thread/${state.activeThread.id}/messages`, { token: state.authToken })));
    assert(!/juma|crossing|settled/.test(stored));
  });
  await step("report freezes the chat and gives the moderator a copy", async () => {
    await btn(a2, "Report or block").click();
    await btn(a2, "Report this chat").click();
    await shot(a2, "report");
    await btn(a2, "Threats, or I feel unsafe").click();
    await a2.getByLabel("Anything else", { exact: false }).fill("said where I live");
    await btn(a2, "Send report").click();
    await a2.getByText("It's frozen for review", { exact: false }).waitFor();
    if (!process.env.ADMIN_PASSWORD) return;
    const m = await open(browser, errors, { viewport: { width: 1100, height: 900 } });
    await m.goto(`${APP}/#admin`); await m.reload();
    await m.getByPlaceholder("Admin username").fill("boss");
    await m.getByPlaceholder("Password").fill(process.env.ADMIN_PASSWORD);
    await btn(m, "Sign in").click();
    await m.getByText("THREAT_OR_VIOLENCE", { exact: false }).first().click();
    await m.getByText("settled J1", { exact: false }).waitFor();
    await shot(m, "moderator");
    await m.setViewportSize({ width: 390, height: 844 }); await shot(m, "moderator-phone"); await m.setViewportSize({ width: 1100, height: 900 });
    await m.getByPlaceholder("Required: note", { exact: false }).fill("checked");
    await btn(m, "Dismiss").click();
    await m.getByText("Queue is empty.").waitFor();
    for (const tab of [/^Urgent/, /^Audit/, /^Users/, /^Admins/]) { await m.getByRole("button", { name: tab }).click(); await m.waitForTimeout(200); }
    await m.getByText("Change your password").waitFor();
    await shot(m, "admins");
    await m.getByRole("button", { name: /^Users/ }).click(); await shot(m, "users");
    await m.setViewportSize({ width: 390, height: 844 }); await m.getByRole("button", { name: /^Admins/ }).click(); await m.waitForTimeout(200); await shot(m, "admins-phone");
  });
  await step("block hides each other, and unblock restores", async () => {
    await tab(j, "Notes");
    await card(j, POST).getByRole("button", { name: /^Report or block/ }).click();
    await btn(j, "Block this person").click();
    await btn(j, "Block").click();
    await card(j, POST).waitFor({ state: "detached" });
    await tab(j, "You");
    await j.getByRole("button", { name: /^People you blocked/ }).click();
    await j.locator(".sheet").getByText(A.handle).waitFor();
    await btn(j, "Unblock").click();
    await j.getByText("You haven't blocked anyone.").waitFor();
    await btn(j, "Close").click();
    await tab(j, "Notes");
    await card(j, POST).waitFor();
  });
  await step("filter by type and area, and take a note down", async () => {
    await btn(j, "Serious").click();
    await j.getByRole("heading", { name: /anything serious/i }).waitFor();
    await btn(j, "Friends").click();
    await card(j, POST).waitFor();
    await btn(j, "All areas").click();
    await j.locator(".sheet").getByRole("button", { name: /^Fumba/ }).click();
    await card(j, POST).waitFor();
    await tab(a2, "You");
    await a2.getByRole("button", { name: /^Your notes/ }).click();
    await card(a2, POST).getByRole("button", { name: "Take down" }).click();
    await btn(a2, "Take it down").click();
    await card(a2, POST).waitFor({ state: "detached" });
    await tab(j, "Notes");
    await card(j, POST).waitFor({ state: "detached" });
  });
  await step("forgot password", async () => {
    await logOut(j);
    await btn(j, "Log in").click(); await btn(j, "Forgot your password?").click();
    await j.getByLabel("Phone number").fill("0" + J.phone.slice(4));
    await btn(j, "Send code").click();
    if (await j.getByText("Please wait 30 seconds", { exact: false }).waitFor({ timeout: 2000 }).then(() => true, () => false)) {
      await j.waitForTimeout(30000);
      await btn(j, "Send code").click();
    }
    await j.getByLabel("6-digit code").waitFor(); await j.waitForTimeout(400);
    await j.getByLabel("6-digit code").fill(codeFor(J.phone));
    await j.getByLabel("New password").fill("password-2");
    await btn(j, "Save and log in").click();
    await onBoard(j);
  });
  assert.deepEqual(errors, []);
  console.log(`\n${done} steps passed, no page errors`);
  await browser.close();
})().catch((e) => { console.error("FAILED after", done, "steps:", e.message.slice(0, 900)); process.exit(1); });
