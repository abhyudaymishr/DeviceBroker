#include "borrow.hpp"
#include <sys/stat.h>

const char *help = R"(DeviceBroker | transactional device borrowing
  borrow init DB INVENTORY
  borrow gateway DB user/NAME     read one borrower command from stdin
  borrow gateway DB owner/NAME    read one trusted adapter command from stdin
  borrow revoke DB GROUP MEMBER
  borrow owner-once LANE_FILE local DB OWNER
  borrow owner-once LANE_FILE ssh SSH_ALIAS
  borrow check

Borrower commands (one whitespace-delimited line, max 8192 bytes):
  submit REQUEST SPONSOR TASK ATOM[,ATOM...] PARENT[,PARENT...]   (- for no parents)
  status SPONSOR TASK           result SPONSOR TASK
  run HANDLE OPERATION SEED     seal HANDLE       cancel HANDLE
  dot HANDLE OPERATION VECTOR_X VECTOR_Y  (unsigned integer CSVs)
  withdraw SPONSOR TASK
For automatically discovered CPUs, declare autocpu POOL OWNER pinned|logical SPONSORS
and run python3 cpu_lender.py LANE_DIRECTORY local DB OWNER on the lender.
Use @NAME for a whole bundle or any@NAME for one available permitted slice. See README.md for a two-host run.
)";
int main(int argc, char **argv) {
    umask(0077);
    try {
        Row args(argv + 1, argv + argc);
        if (args.empty() || args == Row{"--help"}) {
            std::cout << help;
            return 0;
        }
        if (args == Row{"check"}) {
            check_model();
            return 0;
        }
        if (args[0] == "owner-once")
            return owner_once(args);
        bool init = args[0] == "init" && args.size() == 3;
        bool gateway = args[0] == "gateway" && args.size() == 3;
        bool revoke = args[0] == "revoke" && args.size() == 4;
        require(init || gateway || revoke, help);
        Row packet;
        if (gateway) {
            Str line;
            char c = 0;
            while (std::cin.get(c) && c != '\n') {
                require(line.size() < 8192 && c >= 32 && c <= 126, "invalid or oversized frame");
                line.push_back(c);
            }
            require(c == '\n', "incomplete request frame");
            packet = words(line);
        }
        Database db(args[1], init);
        db.run("PRAGMA foreign_keys=ON");
        db.run("PRAGMA synchronous=FULL");
        db.run("BEGIN IMMEDIATE");
        Str reply = "ok";
        if (init)
            initialize(db, args[2]);
        else
            ensure_pool_schema(db);
        if (revoke)
            remove_member(db, args[2], args[3]);
        if (gateway)
            reply = request(db, args[2], packet);
        db.run("COMMIT");
        std::cout << reply << '\n';
        return 0;
    } catch (const std::exception &e) {
        std::cerr << "error: " << e.what() << '\n';
        return 1;
    }
}
