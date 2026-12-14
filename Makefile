CXX ?= c++
CXXFLAGS ?= -O2 -g
CPPFLAGS += -Isrc
FLAGS = -std=c++17 -Wall -Wextra -Wpedantic
SOURCES = src/main.cpp src/broker.cpp src/owner.cpp src/check.cpp
PREFIX ?= $(HOME)/.local
BINDIR = $(DESTDIR)$(PREFIX)/bin
LIBEXECDIR = $(DESTDIR)$(PREFIX)/libexec/devicebroker
.PHONY: all test demo clean install
all: borrow
borrow: $(SOURCES) src/db.hpp src/borrow.hpp
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(FLAGS) $(SOURCES) -lsqlite3 -o $@
install: borrow
	install -d "$(BINDIR)" "$(LIBEXECDIR)/console" "$(LIBEXECDIR)/examples"
	install -m 755 packaging/devicebroker "$(BINDIR)/devicebroker"
	install -m 755 borrow "$(LIBEXECDIR)/borrow"
	install -m 644 packaging/devicebroker.py cpu_lender.py "$(LIBEXECDIR)/"
	install -m 644 console/server.py console/index.html console/style.css console/app.js console/demo.conf "$(LIBEXECDIR)/console/"
	install -m 644 examples/*.conf "$(LIBEXECDIR)/examples/"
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
	python3 -B deploy/build_console.py "$(or $(REVISION),local)"

test-web: web
	node --test tests/web_console.cjs
