#include "borrow.hpp"
#include <fstream>
#include <map>
#include <climits>

namespace {
void arity(const Row &a, size_t n) {
    require(a.size() == n, "wrong number of fields");
}
bool sponsor(const Str &p) {
    return p.size() > 2 && (p.rfind("g.", 0) == 0 || p.rfind("u.", 0) == 0) && identifier(p);
}
Str rights(Database &db, const Str &user, const Str &p) {
    if (p == "u." + user)
        return "seic";
    return db.value("SELECT rights FROM member WHERE p=? AND user=?", {p, user});
}
void access(Database &db, const Str &user, const Str &p, char right) {
    require(rights(db, user, p).find(right) != Str::npos, "permission denied");
}
Row resolve(Database &db, const Str &selector) {
    Row atoms;
    std::set<Str> unique;
    for (auto name : split(selector)) {
        Row names = {name};
        if (name.rfind("@", 0) == 0) {
            Str list = db.value("SELECT atoms FROM bundle WHERE name=?", {name.substr(1)});
            require(!list.empty(), "unknown bundle");
            names = split(list);
        }
        for (auto &atom : names) {
            require(!db.value("SELECT name FROM atom WHERE name=?", {atom}).empty(), "unknown atom");
            require(unique.insert(atom).second, "overlap inside bundle");
            atoms.push_back(atom);
        }
    }
    require(atoms.size() <= 64, "bundle exceeds 64 atoms");
    return atoms;
}
bool any_slice(const Str &selector) {
    return selector.rfind("any@", 0) == 0;
}
std::vector<Rows> eligible_slices(Database &db, const Str &selector, const Str &principal) {
    require(identifier(selector.substr(4)), "expected any@BUNDLE");
    std::vector<Rows> eligible;
    if (!db.run("SELECT 1 FROM cpu_source WHERE pool=?", {selector.substr(4)}).empty()) {
        // Each discovered CPU has exactly one unit charge in its dedicated pool.
        auto rows = db.run("SELECT a.name,a.pool,a.cost,pool.cap FROM atom a JOIN pool ON pool.name=a.pool "
                           "JOIN permit p ON p.atom=a.name WHERE a.pool=? AND a.online=1 AND p.p=? "
                           "ORDER BY a.rowid", {selector.substr(4), principal});
        for (auto &r : rows)
            eligible.push_back({r});
        return eligible;
    }
    for (const auto &atom : resolve(db, selector.substr(3))) {
        auto charges = db.run("SELECT d.atom,d.pool,d.cost,p.cap FROM atom_demand d "
                              "JOIN pool p ON p.name=d.pool JOIN permit a ON a.atom=d.atom "
                              "WHERE a.p=? AND d.atom=?", {principal, atom});
        if (!charges.empty() && std::all_of(charges.begin(), charges.end(), [](const Row &c) {
                return std::stoll(c[2]) <= std::stoll(c[3]);
            }))
            eligible.push_back(std::move(charges));
    }
    return eligible;
}
void close_job(Database &db, const Str &id, const Str &reason) {
    db.run("UPDATE job SET phase='closing',reason=? WHERE id=? AND phase='active'", {reason, id});
    db.run("UPDATE job SET phase='cancelled',reason=? WHERE id=? AND phase='queued'", {reason, id});
}
// A single transaction owns the allocation decision for every logical owner.
void schedule(Database &db) {
    std::set<Str> reserved_atoms;
    std::map<Str, int64_t> used;
    for (auto &r : db.run("SELECT a.pool,sum(a.cost) FROM claim c JOIN atom_demand a ON a.atom=c.atom JOIN "
                          "job j ON j.id=c.job WHERE j.phase IN ('active','closing') GROUP BY a.pool"))
        used[r[0]] = std::stoll(r[1]);
    for (auto &r : db.run(
             "SELECT atom FROM claim JOIN job ON job.id=claim.job WHERE phase IN ('active','closing')"))
        reserved_atoms.insert(r[0]);
    for (auto &j : db.run("SELECT id,actor,p,selector FROM job WHERE phase='queued' ORDER BY id")) {
        const Str &id = j[0];
        if (rights(db, j[1], j[2]).find('s') == Str::npos) {
            close_job(db, id, "policy");
            continue;
        }
        if (!db.run("SELECT 1 FROM dep WHERE job=? AND NOT EXISTS (SELECT 1 FROM job j WHERE j.p=? AND "
                    "j.task=dep.parent AND j.phase='published') LIMIT 1",
                    {id, j[2]})
                 .empty())
            continue;
        if (any_slice(j[3])) {
            // Re-evaluate current availability on each pass.
            // Claims are written only when the whole request can be admitted.
            Str selected;
            for (const auto &charges : eligible_slices(db, j[3], j[2])) {
                const Str &atom = charges.front()[0];
                if (reserved_atoms.count(atom))
                    continue;
                if (std::all_of(charges.begin(), charges.end(), [&](const Row &c) {
                        return used[c[1]] + std::stoll(c[2]) <= std::stoll(c[3]);
                    })) {
                    selected = atom;
                    break;
                }
            }
            if (selected.empty())
                continue;
            db.run("INSERT INTO claim(job,seq,atom) VALUES(?,0,?)", {id, selected});
        }
        if (!db.run("SELECT 1 FROM claim c JOIN atom a ON a.name=c.atom WHERE c.job=? "
                    "AND a.online=0 LIMIT 1", {id}).empty())
            continue;
        auto claims = db.run("SELECT a.atom,a.pool,a.cost,pool.cap FROM claim c JOIN atom_demand a ON "
                             "a.atom=c.atom JOIN pool ON pool.name=a.pool WHERE c.job=?",
                             {id});
        bool fits = true;
        std::map<Str, int64_t> demand;
        for (auto &c : claims) {
            demand[c[1]] += std::stoll(c[2]);
            if (reserved_atoms.count(c[0]) || used[c[1]] + demand[c[1]] > std::stoll(c[3]))
                fits = false;
        }
        // Older ready requests reserve their next turn for overlapping atoms
        // and pool units. Reservations here last only this scheduling pass.
        // Waiters for an already reserved atom do not consume another copy
        // of its pool charge. This leaves disjoint cores available to peers.
        for (const auto &c : claims)
            if (!reserved_atoms.count(c[0]))
                used[c[1]] += std::stoll(c[2]);
        for (const auto &c : claims)
            reserved_atoms.insert(c[0]);
        if (!fits)
            continue;
        db.run("UPDATE job SET phase='active',h=lower(hex(randomblob(24))) WHERE id=?", {id});
        db.run("INSERT INTO fence SELECT DISTINCT c.job,a.owner,0 FROM claim c JOIN atom a ON "
               "a.name=c.atom WHERE c.job=?",
               {id});
    }
}
Str status(Database &db, const Str &id) {
    auto j = db.run("SELECT phase,id,h FROM job WHERE id=?", {id}).at(0);
    return j[0] + " " + j[1] + (j[2].empty() ? "" : " " + j[2]);
}
Str submit(Database &db, const Str &actor, const Row &a) {
    arity(a, 6);
    const auto &q = a[1];
    const auto &p = a[2];
    const auto &task = a[3];
    require(identifier(q) && sponsor(p) && identifier(task) && task != "-",
            "invalid request, sponsor or task");
    access(db, actor, p, 's');
    auto prior = db.run("SELECT id,p,task,selector,deps FROM job WHERE actor=? AND q=?", {actor, q});
    if (!prior.empty()) {
        auto &old = prior[0];
        require(old[1] == p && old[2] == task && old[3] == a[4] && old[4] == a[5],
                "request key reused with different payload");
        return status(db, old[0]);
    }
    auto previous =
        db.run("SELECT phase,deps FROM job WHERE p=? AND task=? ORDER BY id DESC LIMIT 1", {p, task});
    if (!previous.empty())
        require(previous[0][0] == "cancelled" && previous[0][1] == a[5],
                "task exists or dependencies changed");
    Row parents;
    if (a[5] != "-")
        parents = split(a[5]);
    require(parents.size() <= 64, "too many predecessors");
    for (auto &parent : parents)
        require(parent != task &&
                    !db.run("SELECT 1 FROM job WHERE task=? AND p=? LIMIT 1", {parent, p}).empty(),
                "unknown predecessor or cycle");
    require(
        db.value("SELECT count(*)>=128 FROM job WHERE p=? AND phase IN ('queued','active','closing')",
                 {p}) == "0",
        "sponsor queue full");
    Row atoms;
    if (any_slice(a[4])) {
        bool configured = !db.run("SELECT 1 FROM cpu_policy WHERE pool=? AND p=?",
                                  {a[4].substr(4), p}).empty();
        require(configured || !eligible_slices(db, a[4], p).empty(),
                "no permitted feasible slice in bundle");
    }
    else
        atoms = resolve(db, a[4]);
    db.run("INSERT INTO job(q,actor,p,task,selector,deps,phase) VALUES(?,?,?,?,?,?,'queued')",
           {q, actor, p, task, a[4], a[5]});
    Str id = db.value("SELECT last_insert_rowid()");
    for (auto &parent : parents)
        db.run("INSERT INTO dep VALUES(?,?)", {id, parent});
    int order = 0;
    for (auto &atom : atoms) {
        require(!db.run("SELECT 1 FROM permit WHERE p=? AND atom=?", {p, atom}).empty(),
                "device policy denied");
        db.run("INSERT INTO claim(job,seq,atom) VALUES(?,?,?)", {id, std::to_string(order++), atom});
    }
    require(db.run("SELECT 1 FROM claim c JOIN atom_demand a ON a.atom=c.atom JOIN pool ON pool.name=a.pool "
                   "WHERE c.job=? AND pool.name NOT IN (SELECT pool FROM cpu_source) GROUP BY a.pool,pool.cap HAVING sum(a.cost)>pool.cap",
                   {id})
                .empty(),
            "bundle exceeds pool capacity");
    schedule(db);
    return status(db, id);
}
Str user_request(Database &db, const Str &actor, const Row &a) {
    if (a[0] == "submit")
        return submit(db, actor, a);
    if (a[0] == "status" || a[0] == "result" || a[0] == "withdraw") {
        require(a.size() == 3 || (a.size() == 4 && a[0] != "status"), "wrong number of fields");
        require(!rights(db, actor, a[1]).empty(), "permission denied");
        auto j = db.run("SELECT id,phase FROM job WHERE p=? AND task=? ORDER BY id DESC LIMIT 1",
                        {a[1], a[2]});
        require(!j.empty(), "unknown task");
        const Str &id = j[0][0];
        require(a.size() == 3 || a[3] == id, "task now has a newer attempt");
        if (a[0] == "result") {
            access(db, actor, a[1], 'i');
            require(j[0][1] == "published", "output unavailable");
            return "result " +
                   db.value("SELECT output FROM claim WHERE job=? ORDER BY seq DESC LIMIT 1", {id});
        }
        if (a[0] == "withdraw") {
            access(db, actor, a[1], 'c');
            require(j[0][1] == "queued", "withdraw requires queued task");
            close_job(db, id, "withdraw");
            schedule(db);
        }
        return status(db, id);
    }
    require(a.size() >= 2, "missing lease handle");
    auto js = db.run("SELECT id,p,phase,op,seed,kind,xs,ys FROM job WHERE h=?", {a[1]});
    require(!js.empty() && !a[1].empty(), "unknown lease");
    const Row &j = js[0];
    const Str &id = j[0];
    if (a[0] == "run" || a[0] == "dot") {
        bool dot = a[0] == "dot";
        arity(a, dot ? 5 : 4);
        access(db, actor, j[1], 'e');
        require(identifier(a[2]), "invalid operation key");
        Str seed = dot ? "0" : a[3];
        Str xs = dot ? a[3] : "";
        Str ys = dot ? a[4] : "";
        number(seed, modulus - 1);
        if (dot) {
            require(xs.size() + ys.size() <= 7000, "vector frame exceeds budget");
            Row x = split(xs), y = split(ys);
            require(x.size() == y.size() && x.size() <= 512, "vector shape mismatch or size limit");
            for (auto &v : x)
                number(v, modulus - 1);
            for (auto &v : y)
                number(v, modulus - 1);
        }
        if (!j[3].empty()) {
            require(j[3] == a[2] && j[4] == seed && j[5] == a[0] && j[6] == xs && j[7] == ys,
                    "different operation already accepted");
            access(db, actor, j[1], 'i');
            return "recorded " + status(db, id);
        }
        require(j[2] == "active", "lease closed");
        db.run("UPDATE job SET op=?,seed=?,executor=?,kind=?,xs=?,ys=? WHERE id=?",
               {a[2], seed, actor, a[0], xs, ys, id});
        return "accepted " + id;
    }
    if (a[0] == "seal") {
        arity(a, 2);
        access(db, actor, j[1], 'e');
        if (j[2] == "published" || db.value("SELECT reason FROM job WHERE id=?", {id}) == "success")
            return status(db, id);
        require(j[2] == "active" && !j[3].empty() &&
                    db.run("SELECT 1 FROM claim WHERE job=? AND stage!='done'", {id}).empty(),
                "work incomplete");
        close_job(db, id, "success");
    } else if (a[0] == "cancel") {
        arity(a, 2);
        access(db, actor, j[1], 'c');
        close_job(db, id, "cancel");
    } else
        throw std::runtime_error("unknown borrower command");
    return status(db, id);
}
// One authenticated publisher per lender reports observations. A revision read
// precedes discovery, so a delayed report cannot overwrite a newer observation.
Str cpu_inventory(Database &db, const Str &owner, const Row &a) {
    auto source = db.run("SELECT pool,mode,revision,snapshot FROM cpu_source WHERE owner=?", {owner});
    require(!source.empty(), "lender has no dynamic CPU pool");
    const Row &cfg = source[0];
    if (a[0] == "cpu-revision") {
        arity(a, 1);
        return "revision " + cfg[2] + " " + cfg[1];
    }
    arity(a, 4);
    require(a[1] == cfg[2], "stale CPU inventory revision");
    require(a[2] == cfg[1], "CPU placement mode mismatch");
    if (a[3] != cfg[3]) {
        std::set<uint64_t> ids;
        if (a[3] != "-")
            for (auto &token : split(a[3])) {
                auto id = number(token, INT_MAX - 1);
                require(token == std::to_string(id) && ids.insert(id).second, "invalid CPU ID list");
            }
        db.run("UPDATE atom SET online=0 WHERE pool=?", {cfg[0]});
        Str bundle;
        for (auto cpu : ids) {
            Str id = std::to_string(cpu);
            Str atom = cfg[0] + "." + id;
            auto known = db.run("SELECT pool FROM atom WHERE name=?", {atom});
            if (known.empty()) {
                db.run("INSERT INTO atom(name,owner,pool,cost,cpu,online) "
                       "VALUES(?,?,?,1,CASE WHEN ?='pinned' THEN CAST(? AS INTEGER) END,1)",
                       {atom, owner, cfg[0], cfg[1], id});
                db.run("INSERT INTO permit SELECT p,? FROM cpu_policy WHERE pool=?", {atom,cfg[0]});
            } else {
                require(known[0][0] == cfg[0], "dynamic CPU slice name collision");
                db.run("UPDATE atom SET online=1 WHERE name=?", {atom});
            }
            if (!bundle.empty()) bundle += ",";
            bundle += atom;
        }
        // Stop new work on retired slices. Outstanding tickets and every pool
        // charge stay fenced until all owners of that attempt acknowledge drain.
        for (auto &j : db.run("SELECT DISTINCT j.id FROM job j JOIN claim c ON c.job=j.id "
                              "JOIN atom a ON a.name=c.atom WHERE a.pool=? AND a.online=0 "
                              "AND j.phase='active'", {cfg[0]}))
            close_job(db, j[0], "cpu-withdrawn");
        db.run("UPDATE pool SET cap=? WHERE name=?", {std::to_string(ids.size()),cfg[0]});
        db.run("UPDATE bundle SET atoms=? WHERE name=?", {bundle,cfg[0]});
        db.run("UPDATE cpu_source SET snapshot=?,revision=revision+1 WHERE owner=?", {a[3],owner});
        schedule(db);
    }
    // Bound local worker launches by actually runnable stages. One idle poll
    // is still needed for closure acknowledgements on an otherwise quiet owner.
    Str ready = db.value("SELECT count(*) FROM claim c JOIN atom a ON a.name=c.atom "
                         "JOIN job j ON j.id=c.job LEFT JOIN claim prev ON prev.job=c.job "
                         "AND prev.seq=c.seq-1 WHERE a.owner=? AND j.phase='active' AND j.op IS NOT NULL "
                         "AND c.stage='waiting' AND (c.seq=0 OR prev.stage='done')", {owner});
    return "ready " + ready;
}
Str owner_request(Database &db, const Str &owner, const Row &a) {
    if (a[0] == "cpu-revision" || a[0] == "cpu-report")
        return cpu_inventory(db, owner, a);
    require(!db.run("SELECT 1 FROM atom WHERE owner=? UNION ALL SELECT 1 FROM cpu_source WHERE owner=? LIMIT 1", {owner, owner}).empty(), "unknown owner");
    require(a.size() >= 2 && identifier(a[1]), "invalid owner lane");
    if (a[0] == "done" || a[0] == "unavailable") {
        bool unavailable = a[0] == "unavailable";
        arity(a, unavailable ? 3 : 4);
        if (!unavailable)
            number(a[3], modulus - 1);
        auto rows = db.run("SELECT c.stage,c.output,c.job,a.cpu FROM claim c JOIN atom a ON a.name=c.atom WHERE "
                           "a.owner=? AND c.lane=? AND c.ticket=?",
                           {owner, a[1], a[2]});
        require(!rows.empty(), "unknown work ticket");
        if (unavailable) {
            require(!rows[0][3].empty(), "assignment has no CPU binding");
            if (rows[0][0] == "failed")
                return "ack";
            require(rows[0][0] == "running", "work not running");
            db.run("UPDATE claim SET stage='failed' WHERE ticket=?", {a[2]});
            close_job(db, rows[0][2], "cpu-unavailable");
            return "ack";
        }
        if (rows[0][0] == "done")
            require(rows[0][1] == a[3], "completion payload changed");
        else {
            require(rows[0][0] == "running", "work not running");
            db.run("UPDATE claim SET stage='done',output=? WHERE ticket=?", {a[3], a[2]});
        }
        return "ack";
    }
    require(a[0] == "take", "unknown owner command");
    arity(a, 2);
    // This authenticated poll is the owner's acknowledgement for generations
    // without outstanding work. Running tickets keep their entire gang charged.
    db.run("UPDATE fence SET ack=1 WHERE owner=? AND job IN (SELECT id FROM job WHERE phase='closing') "
           "AND NOT EXISTS (SELECT 1 FROM claim c JOIN atom a ON a.name=c.atom WHERE c.job=fence.job "
           "AND a.owner=fence.owner AND c.stage='running')",
           {owner});
    db.run("UPDATE job SET phase=CASE reason WHEN 'success' THEN 'published' ELSE 'cancelled' END "
           "WHERE phase='closing' AND NOT EXISTS (SELECT 1 FROM fence WHERE job=job.id AND ack=0)");
    schedule(db);
    auto find_running = [&]() {
        return db.run("SELECT c.ticket,c.atom,c.input,j.kind,j.xs,j.ys,c.seq,(SELECT count(*) FROM "
                      "claim WHERE job=c.job),a.cpu FROM claim c JOIN job j ON j.id=c.job JOIN atom a ON "
                      "a.name=c.atom WHERE owner=? AND lane=? AND stage='running'",
                      {owner, a[1]});
    };
    auto work = find_running();
    if (work.empty()) {
        auto next =
            db.run("SELECT c.job,c.seq,COALESCE(prev.output,j.seed) FROM claim c JOIN job j ON "
                   "j.id=c.job JOIN atom a ON a.name=c.atom LEFT JOIN claim prev ON prev.job=c.job AND "
                   "prev.seq=c.seq-1 WHERE j.phase='active' AND j.op IS NOT NULL AND a.owner=? AND "
                   "c.stage='waiting' AND (c.seq=0 OR prev.stage='done') ORDER BY j.id,c.seq LIMIT 1",
                   {owner});
        if (next.empty())
            return "idle";
        auto &n = next[0];
        uint64_t input = number(n[2], modulus - 1);
        if (n[1] == "0") {
            for (auto &r : db.run(
                     "SELECT c.output FROM dep d JOIN job child ON child.id=d.job JOIN job p ON "
                     "p.p=child.p AND p.task=d.parent AND p.phase='published' JOIN claim c ON "
                     "c.job=p.id WHERE d.job=? AND c.seq=(SELECT max(seq) FROM claim WHERE job=p.id)",
                     {n[0]}))
                input = (input + number(r[0], modulus - 1)) % modulus;
        }
        db.run("UPDATE claim SET stage='running',lane=?,ticket=lower(hex(randomblob(24))),input=? "
               "WHERE job=? AND seq=?",
               {a[1], std::to_string(input), n[0], n[1]});
        work = find_running();
    }
    const Row &w = work.at(0);
    Str header = w[0] + " " + w[1] + " " + w[2];
    Str placement = w[8].empty() ? "" : "pinned " + w[8] + " ";
    if (w[3] != "dot")
        return placement + "work " + header;
    Row x = split(w[4]), y = split(w[5]);
    size_t seq = std::stoul(w[6]), count = std::stoul(w[7]);
    size_t first = seq * x.size() / count, last = (seq + 1) * x.size() / count;
    auto chunk = [&](const Row &values) {
        Str out;
        for (size_t i = first; i < last; i++) {
            if (i != first)
                out += ",";
            out += values[i];
        }
        return out.empty() ? Str("-") : out;
    };
    return placement + "dot " + header + " " + chunk(x) + " " + chunk(y);
}
} // namespace

// Called inside the same write transaction as the command. Existing single-pool
// inventories retain their original charges and outstanding tickets.
void ensure_pool_schema(Database &db) {
    Str version = db.value("PRAGMA user_version");
    if (version == "3")
        return;
    require(version == "0" || version == "1" || version == "2", "unsupported broker schema version");
    if (version == "0") {
        db.run("CREATE TABLE extra_charge(atom TEXT NOT NULL REFERENCES atom(name),"
               "pool TEXT NOT NULL REFERENCES pool(name),cost INTEGER NOT NULL CHECK(cost>0),"
               "PRIMARY KEY(atom,pool))");
        db.run("CREATE VIEW atom_demand AS SELECT name AS atom,pool,cost FROM atom "
               "UNION ALL SELECT atom,pool,cost FROM extra_charge");
    }
    if (version != "2") {
        db.run("ALTER TABLE atom ADD COLUMN cpu INTEGER");
        db.run("CREATE UNIQUE INDEX owner_cpu ON atom(owner,cpu) WHERE cpu IS NOT NULL");
    }
    db.run("ALTER TABLE atom ADD COLUMN online INTEGER NOT NULL DEFAULT 1");
    db.run("CREATE TABLE cpu_source(pool TEXT PRIMARY KEY REFERENCES pool(name),owner TEXT UNIQUE NOT NULL,"
           "mode TEXT NOT NULL,revision INTEGER DEFAULT 0,snapshot TEXT DEFAULT '-')");
    db.run("CREATE TABLE cpu_policy(pool TEXT REFERENCES cpu_source(pool),p TEXT,PRIMARY KEY(pool,p))");
    db.run("PRAGMA user_version=3");
}

void initialize(Database &db, const Str &path) {
    std::ifstream config(path);
    require(config.good(), "cannot open inventory");
    db.run("CREATE TABLE pool(name TEXT PRIMARY KEY,cap INTEGER NOT NULL)");
    db.run("CREATE TABLE atom(name TEXT PRIMARY KEY,owner TEXT,pool TEXT REFERENCES pool,cost INTEGER "
           "NOT NULL)");
    db.run("CREATE TABLE bundle(name TEXT PRIMARY KEY,atoms TEXT NOT NULL)");
    db.run("CREATE TABLE member(p TEXT,user TEXT,rights TEXT,PRIMARY KEY(p,user))");
    db.run("CREATE TABLE permit(p TEXT,atom TEXT REFERENCES atom,PRIMARY KEY(p,atom))");
    db.run("CREATE TABLE job(id INTEGER PRIMARY KEY AUTOINCREMENT,q TEXT,actor TEXT,p TEXT,task "
           "TEXT,selector TEXT,deps TEXT,phase TEXT,h TEXT UNIQUE,op TEXT,seed TEXT,executor TEXT,kind "
           "TEXT,xs TEXT,ys TEXT,reason TEXT,UNIQUE(actor,q))");
    db.run("CREATE INDEX task_lookup ON job(p,task,id)");
    db.run("CREATE TABLE dep(job INTEGER REFERENCES job,parent TEXT,PRIMARY KEY(job,parent))");
    db.run("CREATE TABLE claim(job INTEGER REFERENCES job,seq INTEGER,atom TEXT REFERENCES atom,stage "
           "TEXT DEFAULT 'waiting',lane TEXT,ticket TEXT UNIQUE,input TEXT,output TEXT,PRIMARY "
           "KEY(job,seq),UNIQUE(job,atom))");
    db.run(
        "CREATE TABLE fence(job INTEGER REFERENCES job,owner TEXT,ack INTEGER,PRIMARY KEY(job,owner))");
    ensure_pool_schema(db);
    Str line;
    int line_no = 0;
    while (std::getline(config, line)) {
        ++line_no;
        Row a = words(line.substr(0, line.find('#')));
        if (a.empty())
            continue;
        try {
            require(a.size() >= 2 && identifier(a[1]), "invalid name");
            if (a[0] == "autocpu") {
                arity(a, 5);
                require(a[1].size() <= 69 && identifier(a[2]) && (a[3]=="logical" || a[3]=="pinned"),
                        "expected autocpu POOL OWNER logical|pinned SPONSORS");
                db.run("INSERT INTO pool VALUES(?,0)", {a[1]});
                db.run("INSERT INTO bundle VALUES(?, '')", {a[1]});
                db.run("INSERT INTO cpu_source(pool,owner,mode) VALUES(?,?,?)", {a[1],a[2],a[3]});
                for (auto &p : split(a[4])) {
                    require(sponsor(p), "invalid dynamic sponsor");
                    db.run("INSERT INTO cpu_policy VALUES(?,?)", {a[1],p});
                }
            } else if (a[0] == "pool") {
                arity(a, 3);
                require(number(a[2], 1000000000) > 0, "empty pool");
                db.run("INSERT INTO pool VALUES(?,?)", {a[1], a[2]});
            } else if (a[0] == "atom" || a[0] == "cpu") {
                bool pinned = a[0] == "cpu";
                arity(a, pinned ? 6 : 5);
                require(identifier(a[2]) && number(a[4], 1000000000) > 0, "invalid atom");
                db.run("INSERT INTO atom(name,owner,pool,cost) VALUES(?,?,?,?)", {a[1], a[2], a[3], a[4]});
                if (pinned) {
                    auto cpu = number(a[5], INT_MAX - 1);
                    db.run("UPDATE atom SET cpu=? WHERE name=?", {std::to_string(cpu), a[1]});
                }
            } else if (a[0] == "charge") {
                arity(a, 4);
                require(number(a[3], 1000000000) > 0, "invalid pool charge");
                require(db.run("SELECT 1 FROM atom_demand WHERE atom=? AND pool=?", {a[1], a[2]}).empty(),
                        "duplicate pool charge");
                db.run("INSERT INTO extra_charge(atom,pool,cost) VALUES(?,?,?)", {a[1], a[2], a[3]});
            } else if (a[0] == "bundle") {
                arity(a, 3);
                require(a[2].find('@') == Str::npos, "nested bundle");
                resolve(db, a[2]);
                db.run("INSERT INTO bundle VALUES(?,?)", {a[1], a[2]});
            } else if (a[0] == "member") {
                arity(a, 4);
                require(sponsor(a[1]) && a[1][0] == 'g' && identifier(a[2]) &&
                            a[3].find_first_not_of("seic") == Str::npos,
                        "invalid membership");
                db.run("INSERT INTO member VALUES(?,?,?)", {a[1], a[2], a[3]});
            } else if (a[0] == "permit") {
                arity(a, 3);
                require(sponsor(a[1]), "invalid sponsor");
                db.run("INSERT INTO permit VALUES(?,?)", {a[1], a[2]});
            } else
                throw std::runtime_error("unknown inventory directive");
        } catch (const std::exception &e) {
            throw std::runtime_error("inventory line " + std::to_string(line_no) + ": " + e.what());
        }
    }
    require(!config.bad() && !db.run("SELECT 1 FROM atom UNION ALL SELECT 1 FROM cpu_source LIMIT 1").empty(),
            "invalid or empty inventory");
    require(db.run("SELECT 1 FROM atom a JOIN cpu_source s ON a.owner=s.owner OR a.pool=s.pool "
                   "OR substr(a.name,1,length(s.pool)+1)=s.pool||'.' LIMIT 1").empty(),
            "dynamic CPU lenders, pools and slice prefixes must be dedicated");
    require(db.run("SELECT 1 FROM extra_charge JOIN cpu_source USING(pool) LIMIT 1").empty(),
            "dynamic CPU pool capacity is dedicated");
    require(db.run("SELECT owner FROM atom GROUP BY owner HAVING count(cpu)>0 AND count(cpu)<count(*)")
                .empty(), "all worker slices on a CPU-pinned lender require a CPU binding");
}
void remove_member(Database &db, const Str &p, const Str &actor) {
    require(!db.run("SELECT 1 FROM member WHERE p=? AND user=?", {p, actor}).empty(),
            "unknown membership");
    db.run("DELETE FROM member WHERE p=? AND user=?", {p, actor});
    for (auto &j : db.run("SELECT id FROM job WHERE p=? AND phase='active'", {p}))
        close_job(db, j[0], "revoked");
    db.run("UPDATE job SET reason='revoked' WHERE p=? AND phase='closing'", {p});
    schedule(db);
}
Str request(Database &db, const Str &principal, const Row &a) {
    require(!a.empty(), "missing command");
    auto pos = principal.find('/');
    require(pos != Str::npos && identifier(principal.substr(pos + 1)), "invalid gateway principal");
    Str name = principal.substr(pos + 1);
    if (principal.substr(0, pos) == "owner")
        return owner_request(db, name, a);
    require(principal.substr(0, pos) == "user", "invalid gateway principal");
    return user_request(db, name, a);
}
