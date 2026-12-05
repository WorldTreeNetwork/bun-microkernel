/* Attribution probe for the initcall target: dump the kernel ring buffer
   (including initcall_debug timings) to the console, then power off. */
#include <fcntl.h>
#include <stdio.h>
#include <sys/klog.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <unistd.h>

static char buf[1 << 21];

int main(void) {
  mkdir("/dev", 0755);
  mount("devtmpfs", "/dev", "devtmpfs", 0, "");
  int fd = open("/dev/console", O_RDWR);
  if (fd >= 0)
    dup2(fd, 1);
  int n = klogctl(3, buf, sizeof buf); /* SYSLOG_ACTION_READ_ALL */
  if (n > 0)
    fwrite(buf, 1, n, stdout);
  printf("\nprobe: done\n");
  fflush(stdout);
  reboot(RB_POWER_OFF);
  return 0;
}
