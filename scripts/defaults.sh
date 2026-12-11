# Launcher defaults. verified-opt promotion stages rewrite this file.
ROOT_MODE_DEFAULT=pmem
INITCALL_BLACKLIST_DEFAULT=param_sysfs_builtin_init
# Host socket for the guest agent's vsock device; empty attaches none.
AGENT_VSOCK_DEFAULT=out/agent.vsock
# Transparent huge pages for guest RAM. on is Cloud Hypervisor's own default.
GUEST_THP_DEFAULT=on
# Extra kernel command-line words; empty adds none.
CMDLINE_EXTRA_DEFAULT=
# Guest kernel. out/kernel/vmlinux-min comes from scripts/build-kernel.sh.
KERNEL_DEFAULT=out/kernel/vmlinux-min
