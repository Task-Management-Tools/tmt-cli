# Expect external environment variables:
# - CC: real C compiler name, default to gcc
# - CFLAGS: C compilation flags
# - INCLUDE_PATHS: include paths (absolute path preferred)

# Set shell
SHELL := $(shell command -v bash)

# Make default to cc for CC, but we actually prefer gcc here
ifeq ($(origin CC),default)
	CC = gcc
endif

INCPATHS := $(foreach dir, $(INCLUDE_PATHS), -I $(dir))
CFLAGS := $(CFLAGS)

SRCS = $(wildcard *.c)
EXES = $(SRCS:%.c=build/%)
DEPS = $(SRCS:%.c=build/%.d)
LOGS = $(SRCS:%.c=build/%.compile.log)

all: build $(EXES)

build/%.d: %.c build
	$(CC) $(INCPATHS) -fdiagnostics-color=never -MM $< $(CFLAGS) -MT build/$* -MF $@

include $(DEPS)

build/%: %.c
	$(CC) $(INCPATHS) -fdiagnostics-color=never $< $(CFLAGS) -o $@ 2> build/$*.compile.log

build:
	[ -d build ] || mkdir build

# clean:
# 	rm -rf build

emit-log:
	@for f in $(LOGS); do \
		if [[ -f $$f ]]; then \
			echo "---- $$f ----" >&2; \
			cat $$f >&2; \
		fi; \
	done

.PHONY: all emit-log
