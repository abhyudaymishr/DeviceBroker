const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { runInNewContext, createContext, runInContext } = require("node:vm");
const { test } = require("node:test");
const { createWebDemo } = require("../console/web_demo.js");

const html = readFileSync("dist/index.html", "utf8");
const snapshot = JSON.parse(html.match(/const snapshot = (.*?);<\/script>/)[1]);

test("demo exercises exclusive allocation, queue, kernel, and release", () => {
  let time = 100;
  const demo = createWebDemo(snapshot, () => time);
  const act = (action, fields) => demo.act({ action, ...fields }).message;
  assert.equal(act("result", { id: 1 }), "result 70");
  const request = {
    key: "queued",
    sponsor: "u.Alice",
    task: "next",
    selector: "east.cpu.0",
  };
  assert.equal(act("submit", request), "queued 6");
  assert.equal(act("submit", request), "queued 6");
  assert.throws(() => act("cancel", { id: 3 }), /cannot perform/);
  assert.equal(act("dot", { id: 2, x: "1,2,3,4", y: "5,6,7,8" }), "accepted 2");
  assert.throws(() => act("seal", { id: 2 }), /Wait for all stages/);
  time += 750;
  assert.equal(act("seal", { id: 2 }), "closing 2");
  assert.equal(demo.read().jobs[0].phase, "queued");
  time += 750;
  assert.equal(act("result", { id: 2 }), "result 70");
  assert.equal(demo.read().jobs[0].phase, "active");
  assert.equal(
    demo.read().atoms.find((a) => a.name === request.selector).lease,
    6,
  );
  assert.equal(createWebDemo(snapshot).read().jobs.length, 5);
});

test("first visit opens a replayable walkthrough without calling the live API", () => {
  const storage = new Map();
  const boot = () => {
    const nodes = new Map();
    const listeners = {};
    const element = (id) => {
      if (!nodes.has(id))
        nodes.set(id, {
          innerHTML: "",
          textContent: "",
          clientWidth: 0,
          open: false,
          addEventListener(name, fn) {
            listeners[name] = fn;
          },
          setAttribute() {},
          showModal() {
            this.open = true;
          },
          close() {
            this.open = false;
            listeners.close();
          },
          focus() {},
        });
      return nodes.get(id);
    };
    const context = createContext({
      structuredClone,
      fetch() {
        throw Error("The demo contacted the live API.");
      },
      location: { hash: "#overview" },
      localStorage: {
        getItem: (key) => storage.get(key),
        setItem: (k, v) => storage.set(k, v),
      },
      window: { addEventListener() {} },
      setInterval() {},
      document: {
        getElementById: element,
        querySelector() {},
        addEventListener(name, fn) {
          listeners[name] = fn;
        },
      },
    });
    for (const script of html.matchAll(/<script>([\s\S]*?)<\/script>/g))
      runInContext(script[1], context);
    return {
      element,
      click: (action) =>
        listeners.click({
          target: { closest: () => ({ dataset: { action } }) },
        }),
    };
  };
  const first = boot();
  assert.match(first.element("environment").textContent, /Interactive demo/);
  assert.equal(first.element("dialog").open, true);
  assert.match(
    first.element("dialogBody").innerHTML,
    /Start with the overview/,
  );
  first.click("guide-next");
  assert.match(
    first.element("dialogBody").innerHTML,
    /Inspect the resource inventory/,
  );
  first.click("guide-next");
  assert.match(first.element("dialogBody").innerHTML, /Request a lease/);
  first.click("guide-next");
  assert.match(first.element("dialogBody").innerHTML, /Finish/);
  first.click("close");
  const returning = boot();
  assert.equal(returning.element("dialog").open, false);
  returning.click("guide");
  assert.match(
    returning.element("dialogBody").innerHTML,
    /Walkthrough · 1 of 4/,
  );
});

test("offline preview and local console boot with their original transport modes", () => {
  assert.match(html, /function createWebDemo/);
  assert.equal(runInNewContext("typeof createWebDemo"), "undefined");
});
