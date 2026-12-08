/* Pid 1. Mount the few filesystems Bun needs, start Mjolnir's boot agent when the VM
   has a vsock device, run Bun, then power off. Works as /init in an initramfs or on a
   writable disk root. */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <unistd.h>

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

  printf("bun-microkernel: init\n");
  fflush(stdout);
  start_agent();

  pid_t pid = fork();
  if (pid < 0) {
    fprintf(stderr, "bun-microkernel: fork: %s\n", strerror(errno));
    power_off();
    return 1;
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
