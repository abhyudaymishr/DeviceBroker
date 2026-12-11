#pragma once
#include <memory>
#include <sqlite3.h>
#include <stdexcept>
#include <string>
#include <vector>

using Str = std::string;
using Row = std::vector<Str>;
using Rows = std::vector<Row>;
inline void require(bool ok, const Str &why) {
    if (!ok)
        throw std::runtime_error(why);
}

class Database {
    sqlite3 *db = nullptr;

  public:
    explicit Database(const Str &path, bool create = false) {
        int flags = SQLITE_OPEN_READWRITE | (create ? SQLITE_OPEN_CREATE : 0);
        if (sqlite3_open_v2(path.c_str(), &db, flags, nullptr) != SQLITE_OK) {
            Str msg = db ? sqlite3_errmsg(db) : "database unavailable";
            sqlite3_close(db);
            throw std::runtime_error(msg);
        }
        sqlite3_busy_timeout(db, 10000);
    }
    Database(const Database &) = delete;
    ~Database() {
        sqlite3_close(db);
    }
    Rows run(const Str &sql, const Row &args = {}) {
        sqlite3_stmt *raw = nullptr;
        require(sqlite3_prepare_v2(db, sql.c_str(), -1, &raw, nullptr) == SQLITE_OK,
                sqlite3_errmsg(db));
        std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> stmt(raw, sqlite3_finalize);
        require(sqlite3_bind_parameter_count(raw) == static_cast<int>(args.size()),
                "SQL argument count");
        int i = 0;
        for (auto &a : args)
            require(sqlite3_bind_text(raw, ++i, a.data(), static_cast<int>(a.size()),
                                      SQLITE_TRANSIENT) == SQLITE_OK,
                    "SQL binding");
        Rows rows;
        int rc;
        while ((rc = sqlite3_step(raw)) == SQLITE_ROW) {
            Row r;
            for (int col = 0; col < sqlite3_column_count(raw); col++) {
                const auto *bytes = sqlite3_column_text(raw, col);
                r.emplace_back(bytes ? reinterpret_cast<const char *>(bytes) : "");
            }
            rows.push_back(std::move(r));
        }
        require(rc == SQLITE_DONE, sqlite3_errmsg(db));
        return rows;
    }
    Str value(const Str &sql, const Row &args = {}) {
        auto rows = run(sql, args);
        return rows.empty() ? "" : rows.front().at(0);
    }
};
