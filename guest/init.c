/* Pid 1. Mount the few filesystems Bun needs, start Mjolnir's boot agent when the VM
   has a vsock device, run Bun, then power off. Works as /init in an initramfs or on a
   writable disk root. With MJ_ENV=vsock on the kernel command line, Bun's environment
   comes from the host over vsock (environment frame v1, see envframe.h). */
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "envframe.h"

extern char **environ;

static void mkdir_p(const char *path, mode_t mode) {
  if (mkdir(path, mode) != 0 && errno != EEXIST)
    fprintf(stderr, "bun-microkernel: mkdir %s: %s\n", path, strerror(errno));
}

static void mount_or_warn(const char *src, const char *tgt, const char *type) {
  /* EBUSY: the kernel already mounted it, as it does for /dev on a disk root. */
  if (mount(src, tgt, type, 0, "") != 0 && errno != EBUSY)
    fprintf(stderr, "bun-microkernel: mount %s: %s\n", tgt, strerror(errno));
}

static void mknod_or_warn(const char *path, mode_t mode, unsigned maj, unsigned min) {
  if (mknod(path, mode | S_IFCHR, makedev(maj, min)) != 0 && errno != EEXIST)
    fprintf(stderr, "bun-microkernel: mknod %s: %s\n", path, strerror(errno));
}

static void power_off(void) {
  fflush(stdout);
  fflush(stderr);
  sync();
  reboot(RB_POWER_OFF);
  fprintf(stderr, "bun-microkernel: poweroff failed: %s\n", strerror(errno));
}

/* True when the hypervisor attached a virtio-vsock device (virtio device ID 19). */
static int have_vsock_device(void) {
  char path[64], id[16];
  for (int i = 0; i < 32; i++) {
    snprintf(path, sizeof path, "/sys/bus/virtio/devices/virtio%d/device", i);
    int fd = open(path, O_RDONLY);
    if (fd < 0)
      return 0;
    ssize_t n = read(fd, id, sizeof id - 1);
    close(fd);
    if (n > 0) {
      id[n] = 0;
      if (strtol(id, NULL, 16) == 19)
        return 1;
    }
  }
  return 0;
}

/* Start Mjolnir's boot agent beside Bun when there is a vsock device for it to serve.
   Its log goes to tmpfs so the console carries only the program's output. */
static void start_agent(void) {
  static const char agent[] = "/bin/mjolnir-boot-agent";
  if (access(agent, X_OK) != 0 || !have_vsock_device())
    return;
  pid_t pid = fork();
  if (pid < 0) {
    fprintf(stderr, "bun-microkernel: fork agent: %s\n", strerror(errno));
    return;
  }
  if (pid == 0) {
    int log = open("/tmp/mjolnir-boot-agent.log", O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (log >= 0) {
      dup2(log, 1);
      dup2(log, 2);
      close(log);
    }
    int null = open("/dev/null", O_RDONLY);
    if (null >= 0) {
      dup2(null, 0);
      close(null);
    }
    char *argv[] = {"mjolnir-boot-agent", NULL};
    char *envp[] = {"PATH=/bin", "HOME=/root", NULL};
    execve(agent, argv, envp);
    _exit(127);
  }
}

/* Copy the resolvers the kernel's ip= autoconfiguration wrote to a regular file.
   Never a symlink: Bun's resolver and c-ares both read /etc/resolv.conf directly. */
static void write_resolv_conf(void) {
  int in = open("/proc/net/pnp", O_RDONLY | O_CLOEXEC);
  if (in < 0)
    return;
  unlink("/etc/resolv.conf");
  int out = open("/etc/resolv.conf", O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0644);
  if (out < 0) {
    fprintf(stderr, "bun-microkernel: resolv.conf: %s\n", strerror(errno));
    close(in);
    return;
  }
  char buf[1024];
  ssize_t n;
  while ((n = read(in, buf, sizeof buf)) > 0)
    if (write(out, buf, (size_t)n) != n) {
      fprintf(stderr, "bun-microkernel: resolv.conf: %s\n", strerror(errno));
      break;
    }
  close(out);
  close(in);
}

/* MJ_ENV=vsock: the host's environment handoff. */
#define ENV_PORT 5100u
#define ENV_HOST_CID 2u
#define ENV_DEADLINE_MS 5000
#define ENV_FAILED 78

struct vsock_addr {
  sa_family_t family;
  unsigned short reserved;
  unsigned int port, cid;
  unsigned char zero[4];
};

static unsigned char env_buf[ENVFRAME_MAX_FRAME + 1];
static struct envframe env_frame;

static long long now_ms(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

/* No values ever reach the console, only the reason. */
static void env_fail(const char *why) {
  fprintf(stderr, "bun-microkernel: env: %s\n", why);
  _exit(ENV_FAILED);
}

/* Connect to the host, read one frame and EOF under one absolute deadline, and parse it.
   Returns only on success. */
static void receive_env(void) {
  long long deadline = now_ms() + ENV_DEADLINE_MS;
  int fd = socket(AF_VSOCK, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
  if (fd < 0)
    env_fail("socket");
  struct vsock_addr host = {.family = AF_VSOCK, .port = ENV_PORT, .cid = ENV_HOST_CID};
  if (connect(fd, (struct sockaddr *)&host, sizeof host) != 0) {
    if (errno != EINPROGRESS)
      env_fail("connect");
    struct pollfd pfd = {.fd = fd, .events = POLLOUT};
    for (;;) {
      long long left = deadline - now_ms();
      if (left <= 0)
        env_fail("connect timeout");
      int r = poll(&pfd, 1, (int)left);
      if (r > 0)
        break;
      if (r < 0 && errno != EINTR)
        env_fail("connect");
    }
    int err = 0;
    socklen_t elen = sizeof err;
    if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &elen) != 0 || err != 0)
      env_fail("connect");
  }
  /* Blocking reads, each bounded by SO_RCVTIMEO set to what is left of the deadline. */
  if (fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) & ~O_NONBLOCK) != 0)
    env_fail("socket");
  size_t n = 0;
  for (;;) {
    long long left = deadline - now_ms();
    if (left <= 0)
      env_fail("timeout");
    struct timeval tv = {.tv_sec = left / 1000, .tv_usec = (left % 1000) * 1000};
    if (setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv) != 0)
      env_fail("socket");
    /* One byte past the largest frame, so oversized input is seen and rejected. */
    ssize_t r = read(fd, env_buf + n, sizeof env_buf - n);
    if (r == 0)
      break;
    if (r < 0) {
      if (errno == EINTR)
        continue;
      env_fail(errno == EAGAIN || errno == EWOULDBLOCK ? "timeout" : "read");
    }
    n += (size_t)r;
    if (n == sizeof env_buf)
      break;
  }
  close(fd);
  const char *why;
  if (envframe_parse(env_buf, n, &env_frame, &why) != 0)
    env_fail(why);
}

int main(void) {
  mkdir_p("/proc", 0555);
  mkdir_p("/sys", 0555);
  mkdir_p("/dev", 0755);
  mkdir_p("/tmp", 01777);
  mkdir_p("/root", 0700);
  mkdir_p("/bin", 0755);
  mkdir_p("/app", 0755);

  mknod_or_warn("/dev/console", 0600, 5, 1);
  mknod_or_warn("/dev/null", 0666, 1, 3);
  mknod_or_warn("/dev/zero", 0666, 1, 5);
  mknod_or_warn("/dev/tty", 0666, 5, 0);
  mknod_or_warn("/dev/ttyS0", 0666, 4, 64);
  mknod_or_warn("/dev/urandom", 0444, 1, 9);

  mount_or_warn("proc", "/proc", "proc");
  mount_or_warn("sysfs", "/sys", "sysfs");
  mount_or_warn("devtmpfs", "/dev", "devtmpfs");
  mount_or_warn("tmpfs", "/tmp", "tmpfs");

  int console = open("/dev/console", O_RDWR);
  if (console >= 0) {
    dup2(console, 0);
    dup2(console, 1);
    dup2(console, 2);
    if (console > 2)
      close(console);
  }

  write_resolv_conf();

  printf("bun-microkernel: init\n");
  fflush(stdout);
  start_agent();

  pid_t pid = fork();
  if (pid < 0) {
    fprintf(stderr, "bun-microkernel: fork: %s\n", strerror(errno));
    power_off();
    return 1;
  }
  if (pid == 0 && getenv("MJ_ENV")) {
    /* vsock is the only transport. Any other value fails closed rather than starting
       Bun with the default environment. */
    if (strcmp(getenv("MJ_ENV"), "vsock") != 0)
      env_fail("unknown MJ_ENV");
    /* Bun gets exactly PATH, HOME, BUN_APP and the host's pairs. Nothing else from
       the kernel command line. A HOME pair from the host replaces the default. */
    char *app = getenv("BUN_APP");
    if (!app)
      app = "/app/main.js";
    static char bun_app[4096];
    if (snprintf(bun_app, sizeof bun_app, "BUN_APP=%s", app) >= (int)sizeof bun_app)
      env_fail("BUN_APP too long");
    receive_env();
    static char *envp[ENVFRAME_MAX_PAIRS + 4];
    size_t e = 0;
    int home = 0;
    for (unsigned i = 0; i < env_frame.count; i++)
      if (strncmp(env_frame.env[i], "HOME=", 5) == 0)
        home = 1;
    envp[e++] = "PATH=/bin";
    if (!home)
      envp[e++] = "HOME=/root";
    envp[e++] = bun_app;
    for (unsigned i = 0; i < env_frame.count; i++)
      envp[e++] = env_frame.env[i];
    envp[e] = NULL;
    char *argv[] = {"bun", app, NULL};
    execve("/bin/bun", argv, envp);
    fprintf(stderr, "bun-microkernel: exec: %s\n", strerror(errno));
    _exit(127);
  }
  if (pid == 0) {
    setenv("HOME", "/root", 1);
    setenv("PATH", "/bin", 1);
    setenv("TMPDIR", "/tmp", 1);
    /* The kernel hands unknown NAME=value command-line words to pid 1 as environment. */
    char *app = getenv("BUN_APP");
    char *argv[] = {"bun", app ? app : "/app/main.js", NULL};
    execve("/bin/bun", argv, environ);
    fprintf(stderr, "bun-microkernel: exec: %s\n", strerror(errno));
    _exit(127);
  }

  int status = 0;
  if (waitpid(pid, &status, 0) < 0)
    fprintf(stderr, "bun-microkernel: wait: %s\n", strerror(errno));
  else if (WIFEXITED(status))
    printf("bun-microkernel: exit %d\n", WEXITSTATUS(status));
  else if (WIFSIGNALED(status))
    printf("bun-microkernel: signal %d\n", WTERMSIG(status));
  else
    printf("bun-microkernel: status %d\n", status);

  power_off();
  return 0;
}
