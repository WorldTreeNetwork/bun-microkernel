# Launcher defaults. verified-opt promotion stages rewrite this file.
ROOT_MODE_DEFAULT=pmem
INITCALL_BLACKLIST_DEFAULT=jent_mod_init,loop_init,nvme_core_init,virtio_rng_driver_init,init_acpi_pm_clocksource,param_sysfs_builtin_init,svm_init,vmx_init,brd_init
# Host socket for the guest agent's vsock device; empty attaches none.
AGENT_VSOCK_DEFAULT=out/agent.vsock
