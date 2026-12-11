"use strict";

// The public demo runs entirely in the browser. Live leases use the native
// broker transport in app.js.
function createWebDemo(initial, now = Date.now) {
  const view = structuredClone(initial);
  const jobs = [...view.jobs].reverse();
  const requests = new Map();
  const atoms = new Map(view.atoms.map((atom) => [atom.name, atom]));
  const bundles = new Map(
    view.bundles.map((bundle) => [bundle.name, bundle.atoms.split(",")]),
  );
  const modulus = 1000000007n;
  const findTask = (sponsor, task) =>
    jobs.findLast((job) => job.p === sponsor && job.task === task);
  // demo.conf uses one unit per charged slice in each pool.
  const used = (pool) =>
    pool.atoms.filter((atom) => atoms.get(atom).lease !== null).length;

  function canGrant(names) {
    return (
      names.every((name) => atoms.get(name).lease === null) &&
      view.pools.every(
        (pool) =>
          used(pool) +
            names.filter((name) => pool.atoms.includes(name)).length <=
          pool.cap,
      )
    );
  }

  function schedule() {
    for (const job of jobs) {
      if (job.phase !== "queued") continue;
      if (
        job.deps !== "-" &&
        job.deps
          .split(",")
          .some((task) => findTask(job.p, task)?.phase !== "published")
      )
        continue;
      const names = job.candidates
        ? job.candidates.filter((name) => canGrant([name])).slice(0, 1)
        : job.stages.map((stage) => stage.atom);
      if (!names.length || !canGrant(names)) continue;
      job.phase = "active";
      job.stages = names.map((atom) => ({ atom, stage: "waiting" }));
      for (const name of names) atoms.get(name).lease = job.id;
    }
  }

  function advance() {
    for (const job of jobs) {
      if (!job.readyAt || now() < job.readyAt) continue;
      delete job.readyAt;
      if (job.phase === "active") {
        for (const stage of job.stages) stage.stage = "done";
      } else if (job.phase === "closing") {
        for (const stage of job.stages) atoms.get(stage.atom).lease = null;
        job.phase = job.reason === "success" ? "published" : "cancelled";
      }
    }
    schedule();
  }

  function submit(request) {
    const { key, sponsor, task, selector } = request;
    const deps = request.deps || "-";
    const previous = requests.get(key);
    if (previous) {
      if (
        previous.p !== sponsor ||
        previous.task !== task ||
        previous.selector !== selector ||
        previous.deps !== deps
      )
        throw Error("This request key already has a different task.");
      return previous;
    }
    const rights = view.rights[sponsor] || "";
    if (!rights.includes("s"))
      throw Error("This sponsor cannot submit requests.");
    if (!/^[A-Za-z0-9_.-]{1,80}$/.test(task) || task === "-")
      throw Error("Enter a valid task name.");
    const existing = findTask(sponsor, task);
    if (existing && (existing.phase !== "cancelled" || existing.deps !== deps))
      throw Error("This task already exists or its predecessors changed.");
    if (
      deps !== "-" &&
      deps
        .split(",")
        .some((parent) => parent === task || !findTask(sponsor, parent))
    )
      throw Error(
        "Every predecessor must be an existing task under this sponsor.",
      );
    const allowed = new Set(
      view.permits
        .filter((permit) => permit.p === sponsor)
        .map((permit) => permit.atom),
    );
    const chooseOne = selector.startsWith("any@");
    const names = chooseOne
      ? (bundles.get(selector.slice(4)) || []).filter((atom) =>
          allowed.has(atom),
        )
      : selector
          .split(",")
          .flatMap((name) =>
            name.startsWith("@") ? bundles.get(name.slice(1)) || [""] : [name],
          );
    if (
      !names.length ||
      new Set(names).size !== names.length ||
      names.some((name) => !allowed.has(name))
    )
      throw Error("Choose distinct slices that this sponsor can lease.");
    if (
      !chooseOne &&
      view.pools.some(
        (pool) =>
          names.filter((name) => pool.atoms.includes(name)).length > pool.cap,
      )
    )
      throw Error("This bundle exceeds pool capacity.");
    const job = {
      id: (jobs.at(-1)?.id || 0) + 1,
      actor: view.actor,
      p: sponsor,
      task,
      selector,
      deps,
      phase: "queued",
      rights,
      stages: chooseOne
        ? []
        : names.map((atom) => ({ atom, stage: "waiting" })),
      candidates: chooseOne ? names : null,
    };
    jobs.push(job);
    requests.set(key, job);
    schedule();
    return job;
  }

  function integer(value) {
    if (!/^\d{1,18}$/.test(value) || BigInt(value) >= modulus)
      throw Error("Use integers from 0 through 1,000,000,006.");
    return BigInt(value);
  }

  function run(job, request) {
    if (job.phase !== "active" || job.op)
      throw Error("This lease cannot start another operation.");
    let value =
      job.deps === "-"
        ? 0n
        : job.deps
            .split(",")
            .reduce(
              (sum, name) => sum + BigInt(findTask(job.p, name).output || 0),
              0n,
            );
    if (request.action === "dot") {
      const x = request.x.split(",");
      const y = request.y.split(",");
      if (
        x.length !== y.length ||
        x.length > 512 ||
        request.x.length + request.y.length > 7000
      )
        throw Error(
          "Use equal-length vectors with at most 512 entries and 7,000 combined characters.",
        );
      value = x.reduce(
        (sum, item, i) => sum + integer(item) * integer(y[i]),
        value,
      );
    } else {
      value += integer(request.seed);
      for (const stage of job.stages)
        for (const char of stage.atom)
          value = (33n * value + BigInt(char.charCodeAt(0))) % modulus;
    }
    job.output = String(value % modulus);
    job.kind = request.action;
    job.op = "web-demo";
    job.stages[0].stage = "running";
    job.readyAt = now() + 750;
  }

  return {
    read() {
      advance();
      return structuredClone({
        ...view,
        jobs: [...jobs].reverse(),
        pools: view.pools.map((pool) => ({ ...pool, used: used(pool) })),
      });
    },
    act(request) {
      advance();
      const { action } = request;
      if (action === "submit") {
        const job = submit(request);
        return { message: job.phase + " " + job.id };
      }
      const job = jobs.find((item) => item.id === request.id);
      const right = {
        result: "i",
        cancel: "c",
        withdraw: "c",
        seal: "e",
        run: "e",
        dot: "e",
      }[action];
      if (!job || !right || !job.rights.includes(right))
        throw Error("This sponsor cannot perform that action.");
      if (action === "result") {
        if (job.phase !== "published")
          throw Error("The result is still pending.");
        return { message: "result " + job.output };
      }
      if (action === "dot" || action === "run") {
        run(job, request);
        return { message: "accepted " + job.id };
      }
      if (action === "withdraw" && job.phase === "queued") {
        job.phase = "cancelled";
        job.reason = "withdraw";
      } else if (
        (action === "cancel" || action === "seal") &&
        job.phase === "active"
      ) {
        if (
          action === "seal" &&
          job.stages.some((stage) => stage.stage !== "done")
        )
          throw Error("Wait for all stages to finish.");
        job.phase = "closing";
        job.reason = action === "seal" ? "success" : "cancel";
        job.readyAt = Math.max(job.readyAt || 0, now() + 750);
      } else {
        throw Error("This action is unavailable for the current lease phase.");
      }
      return { message: job.phase + " " + job.id };
    },
  };
}

if (typeof module !== "undefined") module.exports = { createWebDemo };
