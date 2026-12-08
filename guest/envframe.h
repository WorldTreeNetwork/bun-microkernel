/* Environment frame v1: the parser /init uses for MJ_ENV=vsock. Pure: a buffer in,
   NAME=value strings or a reason out. No allocation, no I/O, no values in reasons.

   Frame: "MJE1", big-endian u32 body length (2..65536), body.
   Body:  big-endian u16 pair count (0..128), then per pair a big-endian u16 key length,
          a big-endian u32 value length, the key bytes and the value bytes.
   The buffer must hold exactly one frame: shorter is "short", longer is "trailing". */
#ifndef ENVFRAME_H
#define ENVFRAME_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define ENVFRAME_HEADER 8u
#define ENVFRAME_MAX_BODY 65536u
#define ENVFRAME_MAX_FRAME (ENVFRAME_HEADER + ENVFRAME_MAX_BODY)
#define ENVFRAME_MAX_PAIRS 128u
#define ENVFRAME_MAX_KEY 128u

struct envframe {
  unsigned count;
  /* NAME=value strings, NULL-terminated. They point into storage. Each pair takes
     key + value + 2 bytes here and at least key + value + 6 in the body, so the
     largest body always fits. */
  char *env[ENVFRAME_MAX_PAIRS + 1];
  char storage[ENVFRAME_MAX_BODY];
};

static uint32_t envframe_be32(const unsigned char *p) {
  return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static uint16_t envframe_be16(const unsigned char *p) { return (uint16_t)(p[0] << 8 | p[1]); }

static int envframe_key_ok(const unsigned char *k, size_t n) {
  if (n < 1 || n > ENVFRAME_MAX_KEY)
    return 0;
  for (size_t i = 0; i < n; i++) {
    unsigned char c = k[i];
    int alpha = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_';
    if (!alpha && !(i > 0 && c >= '0' && c <= '9'))
      return 0;
  }
  return 1;
}

static int envframe_key_reserved(const unsigned char *k, size_t n) {
  static const char *const reserved[] = {"BUN_APP", "PATH", "LD_PRELOAD", "LD_LIBRARY_PATH",
                                         "LD_AUDIT", "MJ_ENV"};
  for (size_t i = 0; i < sizeof reserved / sizeof reserved[0]; i++)
    if (strlen(reserved[i]) == n && memcmp(reserved[i], k, n) == 0)
      return 1;
  return 0;
}

/* Strict UTF-8 (RFC 3629): no overlongs, no surrogates, nothing above U+10FFFF, no NUL. */
static int envframe_utf8_ok(const unsigned char *s, size_t n) {
  size_t i = 0;
  while (i < n) {
    unsigned char c = s[i];
    size_t more;
    unsigned char lo = 0x80, hi = 0xBF;
    if (c == 0)
      return 0;
    if (c < 0x80) {
      i++;
      continue;
    }
    if (c >= 0xC2 && c <= 0xDF)
      more = 1;
    else if (c >= 0xE0 && c <= 0xEF) {
      more = 2;
      if (c == 0xE0)
        lo = 0xA0;
      else if (c == 0xED)
        hi = 0x9F;
    } else if (c >= 0xF0 && c <= 0xF4) {
      more = 3;
      if (c == 0xF0)
        lo = 0x90;
      else if (c == 0xF4)
        hi = 0x8F;
    } else
      return 0;
    if (n - i - 1 < more)
      return 0;
    if (s[i + 1] < lo || s[i + 1] > hi)
      return 0;
    for (size_t j = 2; j <= more; j++)
      if (s[i + j] < 0x80 || s[i + j] > 0xBF)
        return 0;
    i += more + 1;
  }
  return 1;
}

/* Returns 0 and fills out, or -1 and sets *why to a short reason. On failure out holds
   no usable pairs (count 0, env[0] NULL). */
static int envframe_parse(const unsigned char *buf, size_t len, struct envframe *out,
                          const char **why) {
  const unsigned char *keys[ENVFRAME_MAX_PAIRS];
  uint16_t klens[ENVFRAME_MAX_PAIRS];
  out->count = 0;
  out->env[0] = NULL;

#define ENVFRAME_FAIL(reason) \
  do {                        \
    *why = (reason);          \
    out->count = 0;           \
    out->env[0] = NULL;       \
    return -1;                \
  } while (0)

  if (len < ENVFRAME_HEADER)
    ENVFRAME_FAIL("short header");
  if (memcmp(buf, "MJE1", 4) != 0)
    ENVFRAME_FAIL("bad magic");
  uint32_t body = envframe_be32(buf + 4);
  if (body < 2)
    ENVFRAME_FAIL("body too small");
  if (body > ENVFRAME_MAX_BODY)
    ENVFRAME_FAIL("body too large");
  if (len - ENVFRAME_HEADER < body)
    ENVFRAME_FAIL("short frame");
  if (len - ENVFRAME_HEADER > body)
    ENVFRAME_FAIL("trailing data");

  const unsigned char *p = buf + ENVFRAME_HEADER, *end = p + body;
  unsigned count = envframe_be16(p);
  p += 2;
  if (count > ENVFRAME_MAX_PAIRS)
    ENVFRAME_FAIL("too many pairs");

  /* Validate everything first. */
  const unsigned char *q = p;
  for (unsigned i = 0; i < count; i++) {
    if ((size_t)(end - q) < 6)
      ENVFRAME_FAIL("short pair header");
    uint16_t kl = envframe_be16(q);
    uint32_t vl = envframe_be32(q + 2);
    q += 6;
    if ((size_t)(end - q) < kl || (size_t)(end - q) - kl < vl)
      ENVFRAME_FAIL("pair overruns body");
    if (!envframe_key_ok(q, kl))
      ENVFRAME_FAIL("bad key");
    if (envframe_key_reserved(q, kl))
      ENVFRAME_FAIL("reserved key");
    for (unsigned j = 0; j < i; j++)
      if (klens[j] == kl && memcmp(keys[j], q, kl) == 0)
        ENVFRAME_FAIL("duplicate key");
    keys[i] = q;
    klens[i] = kl;
    if (!envframe_utf8_ok(q + kl, vl))
      ENVFRAME_FAIL("bad value");
    q += kl + vl;
  }
  if (q != end)
    ENVFRAME_FAIL("body length mismatch");

  /* Then build NAME=value strings. */
  char *s = out->storage;
  q = p;
  for (unsigned i = 0; i < count; i++) {
    uint16_t kl = envframe_be16(q);
    uint32_t vl = envframe_be32(q + 2);
    q += 6;
    out->env[i] = s;
    memcpy(s, q, kl);
    s += kl;
    *s++ = '=';
    memcpy(s, q + kl, vl);
    s += vl;
    *s++ = 0;
    q += kl + vl;
  }
  out->env[count] = NULL;
  out->count = count;
  *why = NULL;
  return 0;
#undef ENVFRAME_FAIL
}

#endif
