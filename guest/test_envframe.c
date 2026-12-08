/* Host-side tests for the environment frame v1 parser. Run with scripts/test-envframe.sh. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "envframe.h"

static unsigned char buf[ENVFRAME_MAX_FRAME + 64];
static size_t len;
static struct envframe fr;
static int failures, passed;

/* Frame builder. begin() writes the header with a placeholder length; finish() patches
   it to the real body length unless a test wants a wrong one. */
static void put8(unsigned v) { buf[len++] = (unsigned char)v; }
static void put16(unsigned v) {
  put8(v >> 8);
  put8(v);
}
static void put32(unsigned long v) {
  put8((unsigned)(v >> 24) & 0xff);
  put8((unsigned)(v >> 16) & 0xff);
  put8((unsigned)(v >> 8) & 0xff);
  put8((unsigned)v & 0xff);
}
static void begin(unsigned count) {
  len = 0;
  memcpy(buf, "MJE1", 4);
  len = 4;
  put32(0);
  put16(count);
}
static void pair_n(const char *k, size_t kl, const char *v, size_t vl) {
  put16((unsigned)kl);
  put32(vl);
  memcpy(buf + len, k, kl);
  len += kl;
  memcpy(buf + len, v, vl);
  len += vl;
}
static void pair(const char *k, const char *v) { pair_n(k, strlen(k), v, strlen(v)); }
static void set_body_len(unsigned long body) {
  buf[4] = (unsigned char)(body >> 24);
  buf[5] = (unsigned char)(body >> 16);
  buf[6] = (unsigned char)(body >> 8);
  buf[7] = (unsigned char)body;
}
static void finish(void) { set_body_len(len - ENVFRAME_HEADER); }

static void expect_ok(const char *name, unsigned count) {
  const char *why = "unset";
  int r = envframe_parse(buf, len, &fr, &why);
  if (r != 0 || fr.count != count || fr.env[count] != NULL) {
    printf("FAIL %s: r=%d count=%u why=%s\n", name, r, fr.count, why ? why : "-");
    failures++;
  } else {
    passed++;
  }
}

static void expect_err(const char *name, const char *reason) {
  const char *why = NULL;
  int r = envframe_parse(buf, len, &fr, &why);
  if (r == 0 || fr.count != 0 || fr.env[0] != NULL || !why || strcmp(why, reason) != 0) {
    printf("FAIL %s: r=%d why=%s (want %s)\n", name, r, why ? why : "-", reason);
    failures++;
  } else {
    passed++;
  }
}

static void expect_env(const char *name, unsigned i, const char *want, size_t wantlen) {
  if (strlen(fr.env[i]) != wantlen || memcmp(fr.env[i], want, wantlen) != 0) {
    printf("FAIL %s: env[%u] mismatch\n", name, i);
    failures++;
  } else {
    passed++;
  }
}

static void bad_value(const char *name, const char *v, size_t vl) {
  begin(1);
  pair_n("K", 1, v, vl);
  finish();
  expect_err(name, "bad value");
}

static void good_value(const char *name, const char *v, size_t vl) {
  begin(1);
  pair_n("K", 1, v, vl);
  finish();
  expect_ok(name, 1);
}

int main(void) {
  /* Empty map: exactly the bytes from the spec. */
  static const unsigned char empty[] = {0x4d, 0x4a, 0x45, 0x31, 0, 0, 0, 2, 0, 0};
  memcpy(buf, empty, sizeof empty);
  len = sizeof empty;
  expect_ok("empty map", 0);
  begin(0);
  finish();
  if (len != sizeof empty || memcmp(buf, empty, len) != 0) {
    printf("FAIL builder empty map bytes\n");
    failures++;
  }

  begin(1);
  pair("API_KEY", "s3cret");
  finish();
  expect_ok("single pair", 1);
  expect_env("single pair", 0, "API_KEY=s3cret", 14);

  begin(2);
  pair("MULTI", "line one\nline two\n");
  pair("EQ", "a=b==c=");
  finish();
  expect_ok("newline and equals", 2);
  expect_env("newline value", 0, "MULTI=line one\nline two\n", 24);
  expect_env("equals value", 1, "EQ=a=b==c=", 10);

  begin(1);
  pair("EMPTY", "");
  finish();
  expect_ok("empty value", 1);
  expect_env("empty value", 0, "EMPTY=", 6);

  char key[200];
  begin(128);
  for (int i = 0; i < 128; i++) {
    snprintf(key, sizeof key, "K_%d", i);
    pair(key, "v");
  }
  finish();
  expect_ok("128 pairs", 128);
  expect_env("128 pairs last", 127, "K_127=v", 7);

  begin(129);
  for (int i = 0; i < 129; i++) {
    snprintf(key, sizeof key, "K_%d", i);
    pair(key, "v");
  }
  finish();
  expect_err("129 pairs", "too many pairs");

  begin(2);
  pair("DUP", "1");
  pair("DUP", "2");
  finish();
  expect_err("duplicate key", "duplicate key");

  /* Keys differing only by prefix are distinct. */
  begin(2);
  pair("AB", "1");
  pair("ABC", "2");
  finish();
  expect_ok("prefix keys distinct", 2);

  static const char *reserved[] = {"BUN_APP", "PATH", "LD_PRELOAD", "LD_LIBRARY_PATH",
                                   "LD_AUDIT", "MJ_ENV"};
  for (size_t i = 0; i < sizeof reserved / sizeof reserved[0]; i++) {
    begin(1);
    pair(reserved[i], "x");
    finish();
    char name[64];
    snprintf(name, sizeof name, "reserved %s", reserved[i]);
    expect_err(name, "reserved key");
  }
  begin(1);
  pair("PATHX", "x");
  finish();
  expect_ok("PATHX not reserved", 1);

  static const char *bad_keys[] = {"1ABC", "A-B", "A B", "A=B", "A.B", "\xc3\xa9", "A\nB"};
  for (size_t i = 0; i < sizeof bad_keys / sizeof bad_keys[0]; i++) {
    begin(1);
    pair(bad_keys[i], "x");
    finish();
    expect_err("bad key chars", "bad key");
  }
  begin(1);
  pair_n("A\0B", 3, "x", 1);
  finish();
  expect_err("NUL in key", "bad key");
  begin(1);
  pair_n("", 0, "x", 1);
  finish();
  expect_err("empty key", "bad key");
  begin(1);
  pair("_a9", "x");
  finish();
  expect_ok("underscore key", 1);

  memset(key, 'A', 129);
  begin(1);
  pair_n(key, 128, "x", 1);
  finish();
  expect_ok("key 128 bytes", 1);
  begin(1);
  pair_n(key, 129, "x", 1);
  finish();
  expect_err("key 129 bytes", "bad key");

  /* Header length disagrees with the bytes present. */
  begin(1);
  pair("A", "b");
  set_body_len(len - ENVFRAME_HEADER + 1);
  expect_err("short frame", "short frame");
  begin(1);
  pair("A", "b");
  set_body_len(len - ENVFRAME_HEADER - 1);
  expect_err("trailing data", "trailing data");
  begin(1);
  pair("A", "b");
  finish();
  len -= 1;
  expect_err("truncated stream", "short frame");
  begin(1);
  pair("A", "b");
  finish();
  buf[len++] = 0;
  expect_err("byte after frame", "trailing data");
  /* Body length consistent with the buffer but not with the pairs inside it. */
  begin(1);
  pair("A", "b");
  put8(0);
  finish();
  expect_err("pairs shorter than body", "body length mismatch");
  begin(2);
  pair("A", "b");
  finish();
  expect_err("pairs longer than body", "short pair header");
  begin(1);
  put16(1);
  put32(100);
  put8('A');
  finish();
  expect_err("value overruns body", "pair overruns body");
  begin(1);
  put16(1);
  put32(0xffffffffu);
  put8('A');
  finish();
  expect_err("huge value length", "pair overruns body");

  begin(0);
  set_body_len(65537);
  expect_err("length > 65536", "body too large");
  begin(0);
  set_body_len(0xffffffffu);
  expect_err("length 0xffffffff", "body too large");
  begin(0);
  len = 9;
  set_body_len(1);
  expect_err("length 1", "body too small");
  begin(0);
  len = 8;
  set_body_len(0);
  expect_err("length 0", "body too small");
  memcpy(buf, empty, sizeof empty);
  len = 7;
  expect_err("short header", "short header");
  memcpy(buf, empty, sizeof empty);
  buf[3] = '2';
  len = sizeof empty;
  expect_err("bad magic", "bad magic");

  /* Exactly 65536 bytes of body: one pair with a large value. */
  {
    static char big[65536];
    memset(big, 'v', sizeof big);
    size_t vl = 65536 - 2 - 6 - 1;
    begin(1);
    pair_n("K", 1, big, vl);
    finish();
    expect_ok("body exactly 65536", 1);
    if (strlen(fr.env[0]) != vl + 2) {
      printf("FAIL body exactly 65536 length\n");
      failures++;
    }
    begin(1);
    pair_n("K", 1, big, vl + 1);
    finish();
    expect_err("body 65537", "body too large");
  }

  /* UTF-8. */
  good_value("utf8 2-byte", "\xc3\xa9", 2);
  good_value("utf8 3-byte", "\xe2\x82\xac", 3);
  good_value("utf8 4-byte", "\xf0\x9f\x98\x80", 4);
  good_value("utf8 U+D7FF", "\xed\x9f\xbf", 3);
  good_value("utf8 U+E000", "\xee\x80\x80", 3);
  good_value("utf8 U+10FFFF", "\xf4\x8f\xbf\xbf", 4);
  bad_value("NUL in value", "a\0b", 3);
  bad_value("lone continuation", "\x80", 1);
  bad_value("overlong 2-byte C0", "\xc0\xaf", 2);
  bad_value("overlong 2-byte C1", "\xc1\xbf", 2);
  bad_value("overlong 3-byte", "\xe0\x80\xaf", 3);
  bad_value("overlong 4-byte", "\xf0\x80\x80\xaf", 4);
  bad_value("surrogate D800", "\xed\xa0\x80", 3);
  bad_value("surrogate DFFF", "\xed\xbf\xbf", 3);
  bad_value("above U+10FFFF", "\xf4\x90\x80\x80", 4);
  bad_value("F5 lead", "\xf5\x80\x80\x80", 4);
  bad_value("FF byte", "\xff", 1);
  bad_value("truncated 3-byte", "\xe2\x82", 2);
  bad_value("truncated at end", "ok\xf0\x9f\x98", 5);
  bad_value("bad continuation", "\xe2\x28\xa1", 3);

  /* Validation is all-or-nothing: a bad last pair leaves nothing. */
  begin(2);
  pair("GOOD", "1");
  pair("PATH", "/evil");
  finish();
  expect_err("bad last pair rejects all", "reserved key");

  printf("%d passed, %d failed\n", passed, failures);
  return failures ? 1 : 0;
}
