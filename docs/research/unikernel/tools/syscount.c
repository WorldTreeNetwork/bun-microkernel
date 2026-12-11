/*
 * Count the system calls a program and its threads make, by number.
 *
 *   cc -O1 -o syscount syscount.c
 *   ./syscount counts.txt bun guest/main.js 2> detail.log
 *
 * counts.txt gets one "number count" line per system call seen. Standard
 * error gets one line for each path opened, each mmap, mprotect, madvise,
 * prctl and ioctl request. x86-64 Linux only. Follows threads and forks.
 *
 * Used for bun-port.md. strace does the same job where it is installed.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <sys/ptrace.h>
#include <linux/ptrace.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

#define MAX_NR 1024
static long counts[MAX_NR];

static void print_path(pid_t pid, long nr, unsigned long address)
{
	char mem[64], path[256] = {0};
	int fd;

	snprintf(mem, sizeof mem, "/proc/%d/mem", pid);
	fd = open(mem, O_RDONLY);
	if (fd < 0)
		return;
	if (pread(fd, path, sizeof path - 1, address) > 0)
		fprintf(stderr, "PATH %ld %s\n", nr, path);
	close(fd);
}

static void detail(pid_t pid, const struct ptrace_syscall_info *info)
{
	long nr = info->entry.nr;
	const __u64 *a = info->entry.args;

	switch (nr) {
	case SYS_openat: case SYS_newfstatat: case SYS_statx:
		print_path(pid, nr, a[1]);
		break;
	case SYS_open: case SYS_access: case SYS_readlink: case SYS_stat:
		print_path(pid, nr, a[0]);
		break;
	case SYS_mmap:
		fprintf(stderr, "MMAP prot=%llx flags=%llx len=%llu\n", a[2], a[3], a[1]);
		break;
	case SYS_mprotect:
		fprintf(stderr, "MPROTECT prot=%llx\n", a[2]);
		break;
	case SYS_madvise:
		fprintf(stderr, "MADVISE %llu\n", a[2]);
		break;
	case SYS_prctl:
		fprintf(stderr, "PRCTL %llu\n", a[0]);
		break;
	case SYS_ioctl:
		fprintf(stderr, "IOCTL %llx\n", a[1]);
		break;
	}
}

int main(int argc, char **argv)
{
	int status;
	pid_t child;
	FILE *out;

	if (argc < 3) {
		fprintf(stderr, "usage: %s COUNTS_FILE PROGRAM [ARG...]\n", argv[0]);
		return 2;
	}
	child = fork();
	if (child == 0) {
		ptrace(PTRACE_TRACEME, 0, 0, 0);
		raise(SIGSTOP);
		execvp(argv[2], argv + 2);
		_exit(127);
	}
	waitpid(child, &status, 0);
	ptrace(PTRACE_SETOPTIONS, child, 0,
	       PTRACE_O_TRACESYSGOOD | PTRACE_O_TRACECLONE | PTRACE_O_TRACEFORK |
	       PTRACE_O_TRACEVFORK | PTRACE_O_EXITKILL);
	ptrace(PTRACE_SYSCALL, child, 0, 0);

	for (;;) {
		pid_t pid = waitpid(-1, &status, __WALL);
		int sig, deliver = 0;

		if (pid < 0)
			break;
		if (WIFEXITED(status) || WIFSIGNALED(status)) {
			if (pid == child)
				break;
			continue;
		}
		if (!WIFSTOPPED(status))
			continue;
		sig = WSTOPSIG(status);
		if (sig == (SIGTRAP | 0x80)) {
			struct ptrace_syscall_info info;

			if (ptrace(PTRACE_GET_SYSCALL_INFO, pid, sizeof info, &info) > 0 &&
			    info.op == PTRACE_SYSCALL_INFO_ENTRY && info.entry.nr < MAX_NR) {
				counts[info.entry.nr]++;
				detail(pid, &info);
			}
		} else if (sig != SIGTRAP && sig != SIGSTOP) {
			/* A real signal for the program: pass it on. */
			deliver = sig;
		}
		ptrace(PTRACE_SYSCALL, pid, 0, deliver);
	}

	out = fopen(argv[1], "w");
	if (!out)
		return 1;
	for (int nr = 0; nr < MAX_NR; nr++)
		if (counts[nr])
			fprintf(out, "%d %ld\n", nr, counts[nr]);
	fclose(out);
	return 0;
}
