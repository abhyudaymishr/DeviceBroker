CXX ?= c++
CXXFLAGS ?= -O2 -g
CPPFLAGS += -Isrc
FLAGS = -std=c++17 -Wall -Wextra -Wpedantic
SOURCES = src/main.cpp src/broker.cpp src/owner.cpp src/check.cpp
.PHONY: all test demo clean
all: borrow
borrow: $(SOURCES) src/db.hpp src/borrow.hpp
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(FLAGS) $(SOURCES) -lsqlite3 -o $@
test: borrow
	./borrow check
	python3 tests/scenarios.py
	python3 tests/personal.py
	python3 -B tests/console.py
	python3 -B tests/dynamic_cpus.py
demo: borrow
	python3 tests/scenarios.py --demo
clean:
	rm -f borrow

.PHONY: ui
ui: borrow
	python3 console/server.py

.PHONY: web test-web
web: borrow
	python3 -B deploy/build_console.py "$(or $(REVISION),local)" "$(or $(SOURCE_REVISION),local)"

test-web: web
	node --test tests/web_console.cjs
