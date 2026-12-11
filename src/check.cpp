#include "borrow.hpp"
#include <array>
#include <map>
#include <numeric>
#include <queue>

// Port of the supplied finite model. It is deliberately independent of SQLite
// and serves as a reference for the process-level integration scenarios.
void check_model() {
    using State = std::pair<Str, bool>;
    std::array<int, 3> atoms{1, 2, 6};
    std::array<int, 3> submitter{0, 1, 1}; // Alice, Bob, Bob
    std::set<State> seen;
    std::queue<State> todo;
    std::map<Str, int> counts;
    auto visit = [&](State s) {
        if (seen.insert(s).second)
            todo.push(s);
    };
    visit({"QQQ", true});
    while (!todo.empty()) {
        Str phases = todo.front().first;
        bool member = todo.front().second;
        todo.pop();
        auto holding = [](char phase) { return Str("LRFCD").find(phase) != Str::npos; };
        auto allowed = [&](size_t job, int actor) {
            if (job == 2)
                return actor == 0 || (actor == 1 && member);
            return actor == submitter[job];
        };
        auto event = [&](const Str &name, size_t job, char next) {
            Str changed = phases;
            changed[job] = next;
            ++counts[name];
            visit({changed, member});
        };
        require(member || Str("LRF").find(phases[2]) == Str::npos, "revoked lease active");
        for (size_t j = 0; j < 3; j++) {
            char p = phases[j];
            bool free = true;
            for (size_t k = 0; k < 3; k++)
                if (k != j && holding(phases[k]) && (atoms[k] & atoms[j]))
                    free = false;
            require(!holding(p) || free, "double allocation");
            if (p == 'Q' && free && allowed(j, submitter[j]))
                event("grant", j, 'L');
            for (size_t handle = 0; handle < 3; handle++) {
                for (int actor = 0; actor < 2; actor++) {
                    bool accepted = handle == j && p == 'L' && allowed(j, actor);
                    if (accepted)
                        event("start", j, 'R');
                }
            }
            if (p == 'R')
                event("finish", j, 'F');
            if (p == 'L' || p == 'R' || p == 'F')
                event("close", j, p == 'R' ? 'D' : 'C');
            if (p == 'D')
                event("drain", j, 'C');
            if (p == 'C')
                event("release", j, 'X');
        }
        if (member) {
            Str changed = phases;
            if (changed[2] == 'R')
                changed[2] = 'D';
            if (changed[2] == 'L' || changed[2] == 'F')
                changed[2] = 'C';
            ++counts["remove-member"];
            visit({changed, false});
        }
    }
    for (auto s : std::vector<State>{{"RRQ", true}, {"RXR", true}, {"QXD", false}, {"XXX", true}})
        require(seen.count(s) == 1, "missing reference witness");
    require(seen.count({"QRL", true}) == 0, "overlap witness reachable");
    int total = 0;
    for (auto &entry : counts)
        total += entry.second;
    require(seen.size() == 294 && total == 882, "reference graph mismatch");
    std::cout << seen.size() << " states, " << total << " enabled transitions\n";
    for (auto &entry : counts)
        std::cout << entry.first << "=" << entry.second << " ";
    std::cout << "\nAll bounded checks passed.\n";
}
