# Host render test for Dashboard 2.0.  dash2_render.c is the production file
# copied verbatim from drivers/gpu/drm/tiny/.
CC ?= gcc
CFLAGS ?= -O2 -g -std=gnu11 -Wall -Wextra -Werror -Ishim -I.
all: dash2_test
dash2_test: dash2_test.c dash2_render.c begonia_dash2.h dash2_font.h
	$(CC) $(CFLAGS) -o $@ dash2_test.c dash2_render.c
check: dash2_test
	./dash2_test preview
	python3 tools/make_previews.py
clean:
	rm -f dash2_test preview/*.raw
.PHONY: all check clean
