#pragma once
#include "db.hpp"
#include <algorithm>
#include <cstdint>
#include <iostream>
#include <set>
#include <sstream>

inline Row words(const Str &line) {
    std::istringstream in(line);
    Row out;
    for (Str w; in >> w;)
        out.push_back(w);
    return out;
}
inline Row split(const Str &list) {
    Row out;
    size_t start = 0;
    for (;;) {
        size_t next = list.find(',', start);
        out.push_back(list.substr(start, next - start));
        if (next == Str::npos)
            return out;
        start = next + 1;
    }
}
inline bool identifier(const Str &s) {
    return !s.empty() && s.size() <= 80 &&
           s.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-") ==
               Str::npos;
}
inline uint64_t number(const Str &s, uint64_t max) {
    require(!s.empty() && s.size() <= 18 && s.find_first_not_of("0123456789") == Str::npos,
            "invalid integer");
    uint64_t n = std::stoull(s);
    require(n <= max, "integer exceeds limit");
    return n;
}
constexpr uint64_t modulus = 1000000007;
void ensure_pool_schema(Database &);
void initialize(Database &, const Str &);
Str request(Database &, const Str &principal, const Row &);
void remove_member(Database &, const Str &, const Str &);
int owner_once(const Row &);
void check_model();
